"""Database indexes for all MongoDB collections, following ESR compound-index ordering."""

import asyncio
from collections.abc import Mapping
from typing import Any, TypedDict, TypeVar, cast

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorCollection
from pymongo.errors import OperationFailure

from app.constants.browser import BROWSER_PROFILE_TTL_SECONDS
from app.constants.chat import CONVERSATION_ENTRIES_COLLECTION
from app.constants.desk_buckets import EMAIL_VERDICT_TTL_SECONDS
from app.constants.hil import TOOL_READ_ONLY_VERDICT_TTL
from app.constants.log_tags import LogTag
from app.constants.notifications import NOTIFICATION_RETENTION
from app.constants.scouts import SIGNAL_MEMORY_RETENTION
from app.db.mongodb.collections import get_async_collection
from app.db.repositories.approval_ledger import LIVE_ROW_FILTER, LIVE_ROW_INDEX_NAME
from app.db.repositories.conversation_entries import OUTPUTS_DROPPED_FIELD
from app.db.repositories.conversation_migration_guard import RENAMED_ENTRY_FIELDS
from app.db.repositories.conversation_output_retention import HOLDS_CARDS, OUTPUTS_TO_DROP_INDEX
from app.db.repositories.conversation_sweep import SWEEP_DUE_FILTER, SWEEP_INDEX_NAME
from app.db.repositories.link_reports import REPORTER_UNIQUE_INDEX
from app.db.repositories.openui_artifacts import ARTIFACT_USER_CREATED_INDEX
from app.db.repositories.short_links import (
    CONTENT_ID_INDEX,
    LIVE_TARGET_UNIQUE_INDEX,
    SLUG_UNIQUE_INDEX,
    TARGET_HISTORY_INDEX,
    TARGET_INDEX_KEY,
    WORKSPACE_FILE_CONVERSATION_INDEX,
    WORKSPACE_FILE_LIVE_FILTER,
)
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

# Unique keys that enforce correctness, not speed: without them short_links mints duplicates
# and a signal memory write adds a second row instead of replacing the first.
INTEGRITY_CRITICAL_COLLECTIONS = frozenset({"short_links", "signal_memory"})
# The index helpers never read a document, so they take a collection of any document type.
DocumentT = TypeVar("DocumentT", bound=Mapping[str, object])


class IndexOptions(TypedDict, total=False):
    """The create_index options this module passes."""

    name: str
    unique: bool
    sparse: bool
    partialFilterExpression: Mapping[str, object]


class _DuplicateShapeGroup(TypedDict):
    """One $group row of _dedupe_tool_output_shapes: the _ids sharing a (scope, tool_name)."""

    ids: list[ObjectId]


async def create_all_indexes() -> None:
    """Create all database indexes. Called during application startup."""
    try:
        log.set(db={"operation": "create_indexes", "collection": "all"})
        log.info(f"{LogTag.MONGO} Starting comprehensive database index creation...")

        # Create all indexes concurrently for better performance
        index_tasks = [
            create_conversation_indexes(),
            create_file_indexes(),
            create_notification_indexes(),
            create_usage_indexes(),
            create_award_indexes(),
            create_e2b_sandbox_indexes(),
            create_short_link_indexes(),
            create_openui_artifact_indexes(),
            create_approval_ledger_indexes(),
            create_browser_profiles_indexes(),
            create_browser_tasks_indexes(),
            create_llm_call_indexes(),
            create_tool_output_shapes_indexes(),
            create_signal_memory_indexes(),
            create_tool_read_only_verdict_indexes(),
            create_email_verdict_indexes(),
        ]

        # Execute all index creation tasks concurrently
        results = await asyncio.gather(*index_tasks, return_exceptions=True)

        collection_names = [
            "conversations",
            "files",
            "notifications",
            "usage",
            "awards",
            "e2b_sandboxes",
            "short_links",
            "artifacts",
            "approval_ledger",
            "browser_profiles",
            "browser_tasks",
            "llm_calls",
            "tool_output_shapes",
            "signal_memory",
            "tool_read_only_verdicts",
            "email_verdicts",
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
                if collection_name in INTEGRITY_CRITICAL_COLLECTIONS:
                    raise result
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


async def create_file_indexes() -> None:
    """Create indexes for files collection."""
    files_collection = get_async_collection("files")
    try:
        # Create all file indexes concurrently
        await asyncio.gather(
            # For user file queries
            files_collection.create_index([("user_id", 1), ("uploaded_at", -1)]),
            # For specific file lookups (critical)
            files_collection.create_index([("user_id", 1), ("file_id", 1)]),
            # For conversation-based file queries
            files_collection.create_index([("user_id", 1), ("conversation_id", 1)]),
            # For file type filtering
            files_collection.create_index([("user_id", 1), ("content_type", 1)]),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating file indexes", error=str(e), error_type=type(e).__name__
        )
        raise


async def create_notification_indexes() -> None:
    """Create indexes for notifications collection."""
    notifications_collection = get_async_collection("notifications")
    try:
        # Create all notification indexes concurrently
        await asyncio.gather(
            # One document per notification id: a retried producer upserts onto it.
            notifications_collection.create_index("id", unique=True),
            # For user-specific notifications
            notifications_collection.create_index([("user_id", 1), ("created_at", -1)]),
            # For unread notifications
            notifications_collection.create_index(
                [("user_id", 1), ("read", 1), ("created_at", -1)]
            ),
            # For notification type filtering
            notifications_collection.create_index([("user_id", 1), ("type", 1)]),
            notifications_collection.create_index(
                "created_at",
                expireAfterSeconds=int(NOTIFICATION_RETENTION.total_seconds()),
                name="created_at_ttl",
            ),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating notification indexes",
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


async def create_signal_memory_indexes() -> None:
    """Index signal_memory on its unique per-user key, and expire what no brief has seen lately."""
    signal_memory = get_async_collection("signal_memory")
    try:
        await asyncio.gather(
            signal_memory.create_index(
                [("user_id", 1), ("integration_id", 1), ("external_id", 1)], unique=True
            ),
            signal_memory.create_index(
                "last_seen",
                expireAfterSeconds=int(SIGNAL_MEMORY_RETENTION.total_seconds()),
                name="last_seen_ttl",
            ),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating signal memory indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_tool_read_only_verdict_indexes() -> None:
    """Index tool_read_only_verdicts: one verdict per tool shape and classifier, each expiring."""
    verdicts = get_async_collection("tool_read_only_verdicts")
    try:
        # The tool_hash-only key could hold one verdict per shape, whatever judged it.
        await _drop_index_if_present(verdicts, "tool_hash_1")
        await asyncio.gather(
            verdicts.create_index([("tool_hash", 1), ("classifier", 1)], unique=True),
            verdicts.create_index(
                "classified_at",
                expireAfterSeconds=int(TOOL_READ_ONLY_VERDICT_TTL.total_seconds()),
                name="classified_at_ttl",
            ),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating tool_read_only_verdicts indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def _dedupe_tool_output_shapes(
    collection: AsyncIOMotorCollection[DocumentT],
) -> None:
    """Collapse pre-existing (scope, tool_name) duplicates before the unique index build.

    A DB that raced under the pre-index code can hold duplicates, which would
    make the unique index build fail (swallowed) and leave record()'s retry
    without its guarantee. Observed shapes are regenerable, so keep the
    most-observed record per key ($push preserves the $sort) and drop the rest.
    """
    pipeline: list[dict[str, Any]] = [
        {"$sort": {"call_count": -1}},
        {
            "$group": {
                "_id": {"scope": "$scope", "tool_name": "$tool_name"},
                "ids": {"$push": "$_id"},
            }
        },
        {"$match": {"ids.1": {"$exists": True}}},
    ]
    async for row in collection.aggregate(pipeline):
        group: _DuplicateShapeGroup = cast(_DuplicateShapeGroup, row)
        losers = group["ids"][1:]
        await collection.delete_many({"_id": {"$in": losers}})


async def create_tool_output_shapes_indexes() -> None:
    """Create indexes for the tool_output_shapes collection.

    Unique on (scope, tool_name): the observed-shape upsert is keyed on this
    pair, so the index makes "one record per scoped tool" a property of the
    data, not of timing — it rejects a concurrent insert's loser with
    DuplicateKeyError, which record() retries into the winner.
    """
    tool_output_shapes_collection = get_async_collection("tool_output_shapes")
    try:
        await _dedupe_tool_output_shapes(tool_output_shapes_collection)
        await tool_output_shapes_collection.create_index(
            [("scope", 1), ("tool_name", 1)], unique=True
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating tool_output_shapes indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_email_verdict_indexes() -> None:
    """Create indexes for the email_verdicts collection.

    Unique on (user_id, message_id), the key every read and keep uses; a TTL on
    created_at drops a verdict once the sweep after its email can no longer need it.
    """
    email_verdicts_collection = get_async_collection("email_verdicts")
    try:
        await asyncio.gather(
            email_verdicts_collection.create_index(
                [("user_id", 1), ("message_id", 1)], unique=True
            ),
            email_verdicts_collection.create_index(
                "created_at", expireAfterSeconds=EMAIL_VERDICT_TTL_SECONDS
            ),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating email_verdicts indexes",
            error=str(e),
            error_type=type(e).__name__,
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


async def create_usage_indexes() -> None:
    """Create usage_snapshots/usage_daily indexes, including a TTL index for 90-day cleanup."""
    usage_daily_collection = get_async_collection("usage_daily")
    usage_snapshots_collection = get_async_collection("usage_snapshots")
    try:
        await asyncio.gather(
            # Heatmap upsert key + per-user range reads (unique per user-day)
            usage_daily_collection.create_index(
                [("user_id", 1), ("date", 1)], unique=True, name="user_day_unique"
            ),
            # Cross-user percentile threshold aggregation ($match on date range)
            usage_daily_collection.create_index("date", name="daily_date_range"),
            # Primary query: get latest usage by user
            usage_snapshots_collection.create_index(
                [("user_id", 1), ("created_at", -1)], name="user_latest_usage"
            ),
            # Usage history queries by user and date range
            usage_snapshots_collection.create_index(
                [("user_id", 1), ("created_at", 1)], name="user_usage_history"
            ),
            # Hourly aggregation queries (for the new upsert strategy)
            usage_snapshots_collection.create_index(
                [("user_id", 1), ("snapshot_date", 1)], name="user_snapshot_hour"
            ),
            # TTL index for automatic cleanup after 90 days (7,776,000 seconds)
            usage_snapshots_collection.create_index(
                "created_at",
                name="created_at_ttl",
                expireAfterSeconds=7776000,  # 90 days
            ),
            # Plan type filtering
            usage_snapshots_collection.create_index("plan_type", name="plan_type_filter"),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating usage indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_e2b_sandbox_indexes() -> None:
    """
    Create indexes for e2b_sandboxes and e2b_warm_pool collections.

    Query patterns:
    - Sandbox lookup by user_id (1 sandbox per user, unique)
    - Sweeper: scan by last_used_at to find evictable sandboxes
    - Warm pool: claim a ready sandbox by (shard_id, state)
    """
    e2b_sandboxes_collection = get_async_collection("e2b_sandboxes")
    e2b_warm_pool_collection = get_async_collection("e2b_warm_pool")
    try:
        await asyncio.gather(
            e2b_sandboxes_collection.create_index("user_id", unique=True),
            e2b_sandboxes_collection.create_index("last_used_at"),
            e2b_sandboxes_collection.create_index([("shard_id", 1), ("state", 1)]),
            e2b_warm_pool_collection.create_index(
                [("shard_id", 1), ("state", 1), ("created_at", 1)]
            ),
            e2b_warm_pool_collection.create_index(
                "created_at",
                expireAfterSeconds=3600,  # 1 hour TTL on pool entries
            ),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating e2b sandbox indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_openui_artifact_indexes() -> None:
    """Create the artifacts index serving an owner's newest-first reads."""
    try:
        await get_async_collection("artifacts").create_index(
            [("user_id", 1), ("created_at", -1)], name=ARTIFACT_USER_CREATED_INDEX
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating artifact indexes",
            error_type=type(e).__name__,
            error=str(e),
        )
        raise


async def create_short_link_indexes() -> None:
    """Create the short_links and link_reports indexes: one slug namespace, one live link per owned target.

    The live-target index is partial on revoked: False, so a revoked link never
    blocks the next mint and the idempotency read is served by it. The history
    index serves the newest-link read that tells whether the owner turned
    sharing off; the others serve the content origin and a conversation's linked files.
    """
    short_links_collection = get_async_collection("short_links")
    try:
        await asyncio.gather(
            short_links_collection.create_index([("slug", 1)], unique=True, name=SLUG_UNIQUE_INDEX),
            short_links_collection.create_index(
                [("user_id", 1), *TARGET_INDEX_KEY],
                unique=True,
                partialFilterExpression={"revoked": False},
                name=LIVE_TARGET_UNIQUE_INDEX,
            ),
            short_links_collection.create_index(
                [("user_id", 1), *TARGET_INDEX_KEY, ("created_at", -1)], name=TARGET_HISTORY_INDEX
            ),
            short_links_collection.create_index(
                [("user_id", 1), ("target.conversation_id", 1)],
                partialFilterExpression=WORKSPACE_FILE_LIVE_FILTER,
                name=WORKSPACE_FILE_CONVERSATION_INDEX,
            ),
            short_links_collection.create_index(
                [("snapshot.content_id", 1)],
                partialFilterExpression={"snapshot.content_id": {"$type": "string"}},
                name=CONTENT_ID_INDEX,
            ),
            get_async_collection("link_reports").create_index(
                [("slug", 1), ("reporter_key", 1)], unique=True, name=REPORTER_UNIQUE_INDEX
            ),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating short link indexes",
            error_type=type(e).__name__,
            error=str(e),
        )
        raise


async def create_browser_profiles_indexes() -> None:
    """Create indexes for the browser_profiles collection.

    One saved login per (user_id, domain): the unique index makes the upsert in
    BrowserProfilesRepository.upsert_storage_state_blob a get-or-create, and
    serves the per-task lookup before a session is created.
    """
    browser_profiles_collection = get_async_collection("browser_profiles")
    try:
        await browser_profiles_collection.create_index([("user_id", 1), ("domain", 1)], unique=True)
        # Auto-expire session data not used for BROWSER_PROFILE_TTL_DAYS. The clock
        # is `updated_at`, refreshed on every use, so active sites never expire.
        await browser_profiles_collection.create_index(
            [("updated_at", 1)], expireAfterSeconds=BROWSER_PROFILE_TTL_SECONDS
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating browser_profiles indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_browser_tasks_indexes() -> None:
    """Create indexes for the browser_tasks collection.

    The settings history lists a user's tasks newest-first, so index on
    (user_id, created_at desc) to serve that query without a scan; an unattended
    run reads the user's newest handoff on a domain, served by the domain-scoped one.
    """
    browser_tasks_collection = get_async_collection("browser_tasks")
    try:
        await browser_tasks_collection.create_index([("user_id", 1), ("created_at", -1)])
        await browser_tasks_collection.create_index(
            [("user_id", 1), ("handoff_domain", 1), ("created_at", -1)]
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating browser_tasks indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_llm_call_indexes() -> None:
    """Create indexes for the llm_calls ledger — one document per model call.

    Five deliberate query indexes; this is the highest-write collection, so every extra
    index costs on insert. The sixth is a sparse uniqueness constraint making the history
    backfill re-runnable, not a query index.
    """
    llm_calls_collection = get_async_collection("llm_calls")
    try:
        await asyncio.gather(
            # "What did this user spend, call by call, over this window?" — the
            # per-user cost drill-down behind every billing question. ESR: equality
            # on user_id, then the range/sort on created_at.
            llm_calls_collection.create_index(
                [("user_id", 1), ("created_at", -1)], name="user_calls_recent"
            ),
            # "What did this conversation cost, and which calls made it up?" —
            # the per-turn breakdown. Matches on the bare conversation id, so a
            # comms call and its executor children come back as one timeline.
            llm_calls_collection.create_index(
                [("conversation_id", 1), ("created_at", -1)], name="conversation_calls_recent"
            ),
            # "What did this workflow run cost?" — sparse because only calls made
            # inside a workflow execution carry the field, and that is the small
            # minority; a full index would carry a null entry for every chat call.
            llm_calls_collection.create_index(
                "workflow_execution_id", sparse=True, name="workflow_execution_calls"
            ),
            # "What is each lane spending over time?" — the COGS-by-agent split
            # (comms vs executor vs each auxiliary helper) that decides where an
            # optimisation is worth making.
            llm_calls_collection.create_index(
                [("agent_name", 1), ("created_at", -1)], name="agent_calls_recent"
            ),
            # Idempotency key for scripts/backfill_llm_calls.py --apply. Sparse and unique —
            # only backfilled rows carry the field, so the live write path pays nothing.
            llm_calls_collection.create_index(
                "backfill_key", unique=True, sparse=True, name="backfill_idempotency"
            ),
            # Retention: 90 days, matching usage_snapshots. usage_daily is the durable
            # money history and is never expired by this index.
            llm_calls_collection.create_index(
                "created_at",
                name="created_at_ttl",
                expireAfterSeconds=7776000,  # 90 days
            ),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Failed to create llm_calls indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise
