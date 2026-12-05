"""Database indexes for all MongoDB collections, following ESR compound-index ordering."""

import asyncio
from collections.abc import Mapping
from typing import TypedDict, TypeVar

from motor.motor_asyncio import AsyncIOMotorCollection
from pymongo.errors import OperationFailure

from app.constants.chat import CONVERSATION_ENTRIES_COLLECTION
from app.constants.log_tags import LogTag
from app.db.mongodb.collections import get_async_collection
from app.db.repositories.approval_ledger import LIVE_ROW_FILTER, LIVE_ROW_INDEX_NAME
from app.db.repositories.conversation_entries import OUTPUTS_DROPPED_FIELD
from app.db.repositories.conversation_migration_guard import RENAMED_ENTRY_FIELDS
from app.db.repositories.conversation_output_retention import HOLDS_CARDS, OUTPUTS_TO_DROP_INDEX
from app.db.repositories.conversation_sweep import SWEEP_DUE_FILTER, SWEEP_INDEX_NAME
from shared.py.wide_events import log

# Unique indexes that enforce invariants (conversations: the entries' seq and id the
# outbox flush dedupes on): a failed build aborts boot instead of warn-and-continue.
SECURITY_CRITICAL_COLLECTIONS = frozenset({"conversations"})

# Mirrors pymongo's private `_IndexKeyHint` (pymongo.operations) — the shape
# every `create_index` call in this module actually passes: a single field
# name, or an ordered list of (field, direction | "text") pairs.
IndexKeys = str | list[tuple[str, int | str]]

# Mongo's IndexNotFound error code.
_INDEX_NOT_FOUND = 27

# The index helpers never read a document, so they take a collection of any document type.
DocumentT = TypeVar("DocumentT", bound=Mapping[str, object])


class IndexOptions(TypedDict, total=False):
    """The create_index options this module passes."""

    name: str
    unique: bool
    sparse: bool
    partialFilterExpression: Mapping[str, object]


async def create_all_indexes() -> None:
    """Create all database indexes. Called during application startup."""
    try:
        log.set(db={"operation": "create_indexes", "collection": "all"})
        log.info(f"{LogTag.MONGO} Starting comprehensive database index creation...")

        # Create all indexes concurrently for better performance
        index_tasks = [
            create_conversation_indexes(),
            create_award_indexes(),
            create_approval_ledger_indexes(),
        ]

        # Execute all index creation tasks concurrently
        results = await asyncio.gather(*index_tasks, return_exceptions=True)

        collection_names = [
            "conversations",
            "awards",
            "approval_ledger",
        ]

        index_results = {}
        critical_failures: list[tuple[str, Exception]] = []
        for collection_name, result in zip(collection_names, results):
            if isinstance(result, Exception):
                log.error(
                    f"{LogTag.MONGO} Failed to create indexes for collection",
                    collection_name=collection_name,
                    result=result,
                )
                index_results[collection_name] = f"FAILED: {result!s}"
                if collection_name in SECURITY_CRITICAL_COLLECTIONS:
                    critical_failures.append((collection_name, result))
            else:
                index_results[collection_name] = "SUCCESS"

        # Log summary
        successful = sum(1 for result in index_results.values() if result == "SUCCESS")
        total = len(index_results)

        log.info(
            f"{LogTag.MONGO} Database index creation completed",
            successful=successful,
            total=total,
        )

        # Log any failures
        failed_collections = [name for name, result in index_results.items() if result != "SUCCESS"]
        if failed_collections:
            log.warning(
                f"{LogTag.MONGO} Failed to create indexes for collections",
                failed_collections=failed_collections,
            )

        # Fail loud when a security-critical build failed: booting without the
        # unique constraints leaves registration/provisioning unenforced while
        # every healthcheck stays green. Same convention as startup_validation.
        if critical_failures:
            log.error(
                f"{LogTag.MONGO} Security-critical index creation failed — refusing to start",
                failed_collections=[name for name, _ in critical_failures],
            )
            raise RuntimeError(
                "Security-critical MongoDB index creation failed; unique "
                "constraints are NOT enforced — "
                + "; ".join(f"{name}: {error}" for name, error in critical_failures)
                + ". Resolve the cause (e.g. duplicate documents left by a "
                "restore, or the logged Mongo error) and restart."
            )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Critical error during database index creation",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def _drop_index_if_present(collection: AsyncIOMotorCollection[DocumentT], name: str) -> None:
    """Drop an index an older spec created; an index already gone (code 27) is the goal."""
    try:
        await collection.drop_index(name)
    except OperationFailure as e:
        if e.code != _INDEX_NOT_FOUND:
            raise


# One chat per tracked todo: the atomic backstop that makes a racing second create
# (a run and an "Open chat" tap at once) fail, so the loser reads the winner's chat.
# Only chats bound to a todo are in the filter. Shared with the contract suite.
CONVERSATION_ID_UNIQUE_KEYS: IndexKeys = [("conversation_id", 1)]
CONVERSATION_ID_UNIQUE_OPTIONS: IndexOptions = {"unique": True, "name": "conversation_id_unique"}
# The boot check: a head whose embedded messages array no pass marked, or the old build wrote since.
UNMIGRATED_HEAD_KEYS: IndexKeys = [("migrated_fingerprint", 1)]
UNMIGRATED_HEAD_OPTIONS: IndexOptions = {
    "name": "embedded_messages_migrated",
    "partialFilterExpression": {"messages.0": {"$exists": True}},
}
# The boot check: a head with no source this build knows (SOURCELESS_HEADS reads its bounds).
CONVERSATION_SOURCE_KEYS: IndexKeys = [("source", 1)]
CONVERSATION_SOURCE_OPTIONS: IndexOptions = {"name": "conversation_source"}
CONVERSATION_TODO_BINDING_KEYS: IndexKeys = [("user_id", 1), ("todo_id", 1)]
CONVERSATION_TODO_BINDING_OPTIONS: IndexOptions = {
    "unique": True,
    "name": "user_todo_conversation_unique",
    "partialFilterExpression": {"todo_id": {"$type": "string"}},
}


# The sweeper's scan, paged by _id: only heads it has something to finish on, a few among every conversation.
CONVERSATION_SWEEP_KEYS: IndexKeys = [("_id", 1), ("conversation_id", 1)]
CONVERSATION_SWEEP_OPTIONS: IndexOptions = {
    "name": SWEEP_INDEX_NAME,
    "partialFilterExpression": SWEEP_DUE_FILTER,
}


# A conversation's entries: one seq and one id per entry (the protocol's two uniqueness
# guarantees), then one index per cross-conversation read the repository makes.
#: The boot check: an entry still holding a field this stack renamed, one empty index per field.
RENAMED_ENTRY_INDEXES: list[tuple[IndexKeys, IndexOptions]] = [
    (
        [(name, 1)],
        {"name": f"renamed_{name}", "partialFilterExpression": {name: {"$exists": True}}},
    )
    for name in RENAMED_ENTRY_FIELDS
]
#: (user_id, kind) alone, a prefix of user_entry_kind_at, which serves every read it did.
SUPERSEDED_ENTRY_KIND_INDEX = "user_entry_kind"
CONVERSATION_ENTRY_INDEXES: list[tuple[IndexKeys, IndexOptions]] = [
    (
        [("user_id", 1), ("conversation_id", 1), ("seq", 1)],
        {"unique": True, "name": "user_conversation_seq_unique"},
    ),
    (
        [("user_id", 1), ("conversation_id", 1), ("id", 1)],
        {"unique": True, "name": "user_conversation_id_unique"},
    ),
    # the quoted user messages a cross-conversation read looks up
    ([("user_id", 1), ("id", 1)], {"name": "user_entry_id"}),
    # find_owner_of_message and the settles a message read looks up beside its window
    (
        [("user_id", 1), ("reply_id", 1)],
        {
            "name": "user_entry_reply_id",
            "partialFilterExpression": {"reply_id": {"$type": "string"}},
        },
    ),
    # has_sent_message, and list_bot_replies_since: the user's messages after a moment
    ([("user_id", 1), ("kind", 1), ("at", 1)], {"name": "user_entry_kind_at"}),
    # list_pinned_messages
    (
        [("user_id", 1), ("at", 1)],
        {"name": "user_pinned_at", "partialFilterExpression": {"pinned": True}},
    ),
    # the tool output retention sweep: entries with cards, unswept (missing marker) by age
    (
        [(OUTPUTS_DROPPED_FIELD, 1), ("at", 1)],
        {"name": OUTPUTS_TO_DROP_INDEX, "partialFilterExpression": HOLDS_CARDS},
    ),
    # the boot check: an entry still in the old message shape, which only those carry a type
    (
        [("type", 1)],
        {"name": "message_shaped", "partialFilterExpression": {"type": {"$exists": True}}},
    ),
    *RENAMED_ENTRY_INDEXES,
]


async def create_conversation_indexes() -> None:
    """Create indexes for the conversations heads and their conversation_entries."""
    conversations_collection = get_async_collection("conversations")
    entries_collection = get_async_collection(CONVERSATION_ENTRIES_COLLECTION)
    try:
        # Create all conversation indexes concurrently
        await asyncio.gather(
            # Primary compound index for user conversations with sorting (most critical)
            conversations_collection.create_index([("user_id", 1), ("createdAt", -1)]),
            # For specific conversation lookups (extremely critical for performance)
            conversations_collection.create_index([("user_id", 1), ("conversation_id", 1)]),
            # One conversation per id across every user: the thread, events stream and locks key on it.
            conversations_collection.create_index(
                CONVERSATION_ID_UNIQUE_KEYS, **CONVERSATION_ID_UNIQUE_OPTIONS
            ),
            conversations_collection.create_index(UNMIGRATED_HEAD_KEYS, **UNMIGRATED_HEAD_OPTIONS),
            conversations_collection.create_index(
                CONVERSATION_SOURCE_KEYS, **CONVERSATION_SOURCE_OPTIONS
            ),
            # For starred conversations queries
            conversations_collection.create_index(
                [("user_id", 1), ("starred", 1), ("createdAt", -1)]
            ),
            # For "active since <date>" range queries (e.g. the cost/usage dashboard).
            # updatedAt is the only activity timestamp stored as a real BSON date —
            # createdAt is an ISO string and can't be range-queried efficiently.
            conversations_collection.create_index([("updatedAt", -1)]),
            conversations_collection.create_index(
                CONVERSATION_TODO_BINDING_KEYS, **CONVERSATION_TODO_BINDING_OPTIONS
            ),
            conversations_collection.create_index(
                CONVERSATION_SWEEP_KEYS, **CONVERSATION_SWEEP_OPTIONS
            ),
            *(
                entries_collection.create_index(keys, **options)
                for keys, options in CONVERSATION_ENTRY_INDEXES
            ),
        )
        await _drop_index_if_present(entries_collection, SUPERSEDED_ENTRY_KIND_INDEX)

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating conversation indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_award_indexes() -> None:
    """Create indexes for awards collection (each badge earnable once per user)."""
    awards_collection = get_async_collection("awards")
    try:
        await awards_collection.create_index(
            [("user_id", 1), ("key", 1)],
            unique=True,
            name="user_key_unique",
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating award indexes",
            error_type=type(e).__name__,
            error=str(e),
        )
        raise


async def create_approval_ledger_indexes() -> None:
    """Create indexes for the approval_ledger collection.

    Partial unique (conversation_id, fingerprint) over live rows IS the dedup atomicity: the
    loser of a concurrent propose reads the winner's id. delivering_since serves the sweep
    of decisions whose hand-off failed, (action, executing_started_at) the reconciler.
    """
    approval_ledger_collection = get_async_collection("approval_ledger")
    try:
        await asyncio.gather(
            approval_ledger_collection.create_index("approval_id", unique=True),
            approval_ledger_collection.create_index(
                [("conversation_id", 1), ("fingerprint", 1)],
                unique=True,
                partialFilterExpression=LIVE_ROW_FILTER,
                name=LIVE_ROW_INDEX_NAME,
            ),
            approval_ledger_collection.create_index([("conversation_id", 1), ("outcome", 1)]),
            approval_ledger_collection.create_index(
                [("owner_run_type", 1), ("owner_id", 1), ("created_at", 1)]
            ),
            approval_ledger_collection.create_index([("action", 1), ("executing_started_at", 1)]),
            approval_ledger_collection.create_index(
                "delivering_since",
                partialFilterExpression={"delivering_since": {"$type": "date"}},
            ),
            # A user's undecided approvals, oldest first: the brief's approval candidates.
            approval_ledger_collection.create_index(
                [("user_id", 1), ("outcome", 1), ("created_at", 1)]
            ),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating approval_ledger indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise
