"""Database indexes for all MongoDB collections, following ESR compound-index ordering."""

import asyncio
from collections.abc import Mapping
from typing import Any, NotRequired, TypedDict, TypeVar, Unpack, cast

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorCollection
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import OperationFailure

from app.constants.auth import InstanceRole
from app.constants.briefing import PENDING_BRIEF_ITEM_RETENTION_SECONDS
from app.constants.browser import BROWSER_PROFILE_TTL_SECONDS
from app.constants.chat import CONVERSATION_ENTRIES_COLLECTION
from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.desk_buckets import EMAIL_VERDICT_TTL_SECONDS
from app.constants.hil import TOOL_READ_ONLY_VERDICT_TTL
from app.constants.log_tags import LogTag
from app.constants.notifications import NOTIFICATION_RETENTION
from app.constants.payments import CLAIMED_STATUS
from app.constants.scouts import SIGNAL_MEMORY_RETENTION
from app.constants.waits import WAIT_TTL_SECONDS
from app.db.mongodb.collections import get_async_collection
from app.db.repositories.approval_ledger import LIVE_ROW_FILTER, LIVE_ROW_INDEX_NAME
from app.db.repositories.conversation_entries import OUTPUTS_DROPPED_FIELD
from app.db.repositories.conversation_migration_guard import RENAMED_ENTRY_FIELDS
from app.db.repositories.conversation_output_retention import HOLDS_CARDS, OUTPUTS_TO_DROP_INDEX
from app.db.repositories.conversation_sweep import SWEEP_DUE_FILTER, SWEEP_INDEX_NAME
from app.db.repositories.integrations import integration_repository
from app.db.repositories.link_reports import REPORTER_UNIQUE_INDEX
from app.db.repositories.local_credentials import local_credentials_repository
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
from app.db.repositories.users import user_repository
from app.helpers.integration_helpers import dedup_server_url_key
from shared.py.wide_events import log

# Unique indexes that enforce invariants (conversations: the entries' seq and id the
# outbox flush dedupes on): a failed build aborts boot instead of warn-and-continue.
SECURITY_CRITICAL_COLLECTIONS = frozenset(
    {
        "auth_credentials",
        "auth_invites",
        "composio_toolkits",
        "conversations",
        "instance_settings",
        "provider_credentials",
    }
)

# Mirrors pymongo's private `_IndexKeyHint` (pymongo.operations) — the shape
# every `create_index` call in this module actually passes: a single field
# name, or an ordered list of (field, direction | "text") pairs.
IndexKeys = str | list[tuple[str, int | str]]

# Mongo's IndexNotFound error code.
_INDEX_NOT_FOUND = 27

# Unique keys that enforce correctness, not speed: without them short_links mints duplicates
# and a brief, scout, signal memory or briefing state write adds a second row instead of replacing the first.
INTEGRITY_CRITICAL_COLLECTIONS = frozenset(
    {"short_links", "briefings", "scouts", "signal_memory", "briefing_state"}
)
# The index helpers never read a document, so they take a collection of any document type.
DocumentT = TypeVar("DocumentT", bound=Mapping[str, object])


class IndexOptions(TypedDict, total=False):
    """The create_index options this module passes."""

    name: str
    unique: bool
    sparse: bool
    partialFilterExpression: Mapping[str, object]


class _IndexSpec(TypedDict):
    """One list_indexes entry, narrowed to the fields the slot-index migration reads."""

    name: str
    key: Mapping[str, int]
    partialFilterExpression: NotRequired[Mapping[str, object]]


class _DuplicateShapeGroup(TypedDict):
    """One $group row of _dedupe_tool_output_shapes: the _ids sharing a (scope, tool_name)."""

    ids: list[ObjectId]


SERVER_URL_BACKFILL_BATCH_SIZE = 500


class _McpConfigProjection(BaseModel):
    server_url: str | None = None


class _ServerUrlBackfillRow(BaseModel):
    """The projection _backfill_custom_server_url_keys reads."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: object = Field(alias="_id")
    integration_id: str
    created_by: str | None = None
    mcp_config: _McpConfigProjection | None = None


class _SlugBackfillDoc(TypedDict):
    """The projection _backfill_integration_slugs reads."""

    integration_id: str
    name: NotRequired[str]
    category: NotRequired[str]


async def create_all_indexes() -> None:
    """Create all database indexes. Called during application startup."""
    try:
        log.set(db={"operation": "create_indexes", "collection": "all"})
        log.info(f"{LogTag.MONGO} Starting comprehensive database index creation...")

        # Create all indexes concurrently for better performance
        index_tasks = [
            create_user_indexes(),
            create_conversation_indexes(),
            create_todo_indexes(),
            create_project_indexes(),
            create_note_indexes(),
            create_file_indexes(),
            create_calendar_indexes(),
            create_blog_indexes(),
            create_notification_indexes(),
            create_reminder_indexes(),
            create_workflow_indexes(),
            create_payment_indexes(),
            create_processed_webhook_indexes(),
            create_usage_indexes(),
            create_integration_indexes(),
            create_user_integration_indexes(),
            create_user_instructions_indexes(),
            create_device_token_indexes(),
            create_installed_skills_indexes(),
            # Security-critical (see SECURITY_CRITICAL_COLLECTIONS): these unique
            # indexes are what enforce the bootstrap-admin claim and the provisioning
            # upsert keys, so their creators must run with the rest.
            create_local_credential_indexes(),
            create_local_invite_indexes(),
            create_instance_settings_indexes(),
            create_composio_toolkit_indexes(),
            create_provider_credential_indexes(),
            create_workflow_execution_indexes(),
            create_briefing_indexes(),
            create_award_indexes(),
            create_bot_session_indexes(),
            create_e2b_sandbox_indexes(),
            create_short_link_indexes(),
            create_openui_artifact_indexes(),
            create_approval_ledger_indexes(),
            create_pending_platform_registration_indexes(),
            create_browser_profiles_indexes(),
            create_browser_tasks_indexes(),
            create_llm_call_indexes(),
            create_playbook_indexes(),
            create_tool_output_shapes_indexes(),
            create_pending_brief_item_indexes(),
            create_scout_indexes(),
            create_signal_memory_indexes(),
            create_tool_read_only_verdict_indexes(),
            create_email_verdict_indexes(),
            create_wait_indexes(),
            create_briefing_state_indexes(),
        ]

        # Execute all index creation tasks concurrently
        results = await asyncio.gather(*index_tasks, return_exceptions=True)

        collection_names = [
            "users",
            "conversations",
            "todos",
            "projects",
            "notes",
            "files",
            "calendar",
            "blog",
            "notifications",
            "reminders",
            "workflows",
            "payments",
            "processed_webhooks",
            "usage",
            "integrations",
            "user_integrations",
            "user_instructions",
            "device_tokens",
            "skills",
            "auth_credentials",
            "auth_invites",
            "instance_settings",
            "composio_toolkits",
            "provider_credentials",
            "workflow_executions",
            "briefings",
            "awards",
            "bot_sessions",
            "e2b_sandboxes",
            "short_links",
            "artifacts",
            "approval_ledger",
            "pending_platform_registrations",
            "browser_profiles",
            "browser_tasks",
            "llm_calls",
            "playbooks",
            "tool_output_shapes",
            "pending_brief_items",
            "scouts",
            "signal_memory",
            "tool_read_only_verdicts",
            "email_verdicts",
            "waits",
            "briefing_state",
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


async def create_user_indexes() -> None:
    """Create indexes for users collection."""
    users_collection = get_async_collection("users")
    try:
        # Create all user indexes concurrently
        await asyncio.gather(
            # Email unique index (primary lookup method)
            users_collection.create_index("email", unique=True),
            # Onboarding status with creation date
            users_collection.create_index([("onboarding.completed", 1), ("created_at", -1)]),
            # Cache cleanup index (sparse since not all users have cached_at)
            users_collection.create_index("cached_at", sparse=True),
            # Activity-status sweeps: every branch of the last-seen $or, the never-seen
            # (null) ones included, which a sparse index cannot serve.
            users_collection.create_index(
                [("last_active_at", 1), ("created_at", 1)], name="last_seen"
            ),
            # Inactive email tracking index (sparse since not all users have this field)
            users_collection.create_index("last_inactive_email_sent", sparse=True),
            # Platform links indexes for bot authentication (unique + sparse: only bot users have these,
            # and a single platform account must not be linked to multiple GAIA users)
            users_collection.create_index("platform_links.discord.id", unique=True, sparse=True),
            users_collection.create_index("platform_links.slack.id", unique=True, sparse=True),
            users_collection.create_index("platform_links.telegram.id", unique=True, sparse=True),
            users_collection.create_index("platform_links.whatsapp.id", unique=True, sparse=True),
        )
        await _drop_index_if_present(users_collection, "last_active_at_1")

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating user indexes", error=str(e), error_type=type(e).__name__
        )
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


# One open todo per user per outside object (a Gmail thread): the atomic backstop that
# makes a racing second create fail. Completing a todo drops it out of the filter, so the
# object can be tracked again. Shared with the contract suite, which builds this exact spec.
TODO_OPEN_EXTERNAL_REF_KEYS: IndexKeys = [
    ("user_id", 1),
    ("external_ref.source", 1),
    ("external_ref.id", 1),
]
TODO_OPEN_EXTERNAL_REF_OPTIONS: IndexOptions = {
    "unique": True,
    "name": "user_open_external_ref_unique",
    "partialFilterExpression": {"external_ref.id": {"$type": "string"}, "completed": False},
}


async def create_todo_indexes() -> None:
    """Create indexes for todos collection."""
    todos_collection = get_async_collection("todos")
    try:
        # Create all todo indexes concurrently
        await asyncio.gather(
            # Primary compound index for user todos with sorting
            todos_collection.create_index([("user_id", 1), ("created_at", -1)]),
            # Project-based queries
            todos_collection.create_index([("user_id", 1), ("project_id", 1)]),
            # Enhanced compound indexes for complex filtering
            todos_collection.create_index([("user_id", 1), ("completed", 1), ("created_at", -1)]),
            todos_collection.create_index([("user_id", 1), ("priority", 1), ("created_at", -1)]),
            todos_collection.create_index([("user_id", 1), ("due_date", 1)]),
            # For overdue queries (critical for performance) - sparse for due_date
            todos_collection.create_index(
                [("user_id", 1), ("due_date", 1), ("completed", 1)], sparse=True
            ),
            # For project + completion status queries
            todos_collection.create_index([("user_id", 1), ("project_id", 1), ("completed", 1)]),
            # For label-based filtering (sparse since not all todos have labels)
            todos_collection.create_index([("user_id", 1), ("labels", 1)], sparse=True),
            # Text search index for title and description
            todos_collection.create_index([("title", "text"), ("description", "text")]),
            # For subtask operations (sparse since not all todos have subtasks)
            todos_collection.create_index([("user_id", 1), ("subtasks.id", 1)], sparse=True),
            # For workflow_id lookups (sparse — most todos won't have workflow_id)
            todos_collection.create_index(
                [("user_id", 1), ("workflow_id", 1)], sparse=True, name="user_workflow"
            ),
            # For date range + created_at sort queries
            todos_collection.create_index(
                [("user_id", 1), ("due_date", 1), ("created_at", -1)],
                sparse=True,
                name="user_due_created",
            ),
            # For completed + due_date queries (overdue/today filters)
            todos_collection.create_index(
                [("user_id", 1), ("completed", 1), ("due_date", 1)],
                name="user_completed_due",
            ),
            # For project + due_date queries
            todos_collection.create_index(
                [("user_id", 1), ("project_id", 1), ("due_date", 1)],
                name="user_project_due",
            ),
            # For tracked-todo cron sweeps: ESR ordering, equality (labels, completed) then
            # range (scheduled_at, gaia_retry_count).
            todos_collection.create_index(
                [
                    ("labels", 1),
                    ("completed", 1),
                    ("scheduled_at", 1),
                    ("gaia_retry_count", 1),
                ],
                name="tracked_sweep",
            ),
            # Per-resource triggers are found by Composio instance id (cross-user); account-level
            # triggers (Gmail) carry no instance id and are found by user + trigger name instead.
            todos_collection.create_index(
                "trigger_subscriptions.composio_trigger_ids",
                name="subscription_trigger_ids",
                sparse=True,
            ),
            todos_collection.create_index(
                [("user_id", 1), ("trigger_subscriptions.trigger_name", 1)],
                name="user_subscription_trigger_name",
                sparse=True,
            ),
            todos_collection.create_index(
                TODO_OPEN_EXTERNAL_REF_KEYS, **TODO_OPEN_EXTERNAL_REF_OPTIONS
            ),
            # The brief's look-back: a user's todos completed since a moment, newest first.
            todos_collection.create_index(
                [("user_id", 1), ("completed", 1), ("completed_at", 1)],
                name="user_completed_at",
            ),
            # A user's todos about one kind of outside object opened or completed since a
            # moment: one index per branch of that read's $or.
            todos_collection.create_index(
                [("user_id", 1), ("external_ref.source", 1), ("created_at", 1)],
                name="user_external_ref_created",
            ),
            todos_collection.create_index(
                [("user_id", 1), ("external_ref.source", 1), ("completed_at", 1)],
                name="user_external_ref_completed",
            ),
            # A parent's sub-todos: listing, open counts, and completion/deletion cascades.
            todos_collection.create_index(
                [("user_id", 1), ("parent_todo_id", 1), ("completed", 1)],
                name="user_parent_todo",
                partialFilterExpression={"parent_todo_id": {"$type": "string"}},
            ),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating todo indexes", error=str(e), error_type=type(e).__name__
        )
        raise


async def create_project_indexes() -> None:
    """Create indexes for projects collection."""
    projects_collection = get_async_collection("projects")
    try:
        # Create all project indexes concurrently
        await asyncio.gather(
            # Primary compound index for user projects
            projects_collection.create_index([("user_id", 1), ("created_at", -1)]),
            # For default project lookup
            projects_collection.create_index([("user_id", 1), ("is_default", 1)]),
            # For project name searches
            projects_collection.create_index([("user_id", 1), ("name", 1)]),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating project indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_note_indexes() -> None:
    """Create indexes for notes collection."""
    notes_collection = get_async_collection("notes")
    try:
        # Create all note indexes concurrently
        await asyncio.gather(
            # For user-specific note queries
            notes_collection.create_index([("user_id", 1), ("created_at", -1)]),
            # For individual note lookups
            notes_collection.create_index([("user_id", 1), ("_id", 1)]),
            # For auto-created notes filtering (sparse since not all notes have this field)
            notes_collection.create_index([("user_id", 1), ("auto_created", 1)], sparse=True),
            # Text search index for content search
            notes_collection.create_index([("plaintext", "text"), ("title", "text")]),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating note indexes", error=str(e), error_type=type(e).__name__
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


async def create_calendar_indexes() -> None:
    """Create indexes for calendar collection."""
    calendars_collection = get_async_collection("calendar")
    try:
        # Create all calendar indexes concurrently
        await asyncio.gather(
            # For user calendar preferences
            calendars_collection.create_index("user_id"),
            # For event queries
            calendars_collection.create_index([("user_id", 1), ("event_date", 1)]),
            # For calendar selection queries
            calendars_collection.create_index([("user_id", 1), ("selected_calendars", 1)]),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating calendar indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_blog_indexes() -> None:
    """Create indexes for blog collection."""
    blog_collection = get_async_collection("blog")
    try:
        # Create all blog indexes concurrently
        await asyncio.gather(
            blog_collection.create_index("slug", unique=True),
            # Date-based sorting
            blog_collection.create_index([("date", -1)]),
            blog_collection.create_index("category"),
            # Author queries
            blog_collection.create_index("authors"),
            # Compound index for published blogs
            blog_collection.create_index([("date", -1), ("category", 1)]),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating blog indexes", error=str(e), error_type=type(e).__name__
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


async def create_reminder_indexes() -> None:
    """Create indexes for the reminders collection."""
    reminders_collection = get_async_collection("reminders")
    try:
        await asyncio.gather(
            reminders_collection.create_index([("user_id", 1)]),
            reminders_collection.create_index([("status", 1)]),
            reminders_collection.create_index([("scheduled_at", 1)]),
            reminders_collection.create_index([("type", 1)]),
            reminders_collection.create_index([("user_id", 1), ("status", 1)]),
            reminders_collection.create_index([("status", 1), ("scheduled_at", 1)]),
            reminders_collection.create_index([("user_id", 1), ("type", 1)]),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating reminder indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_workflow_indexes() -> None:
    """Create indexes for workflows collection for optimal query performance."""
    workflows_collection = get_async_collection("workflows")
    try:
        # The old non-unique slug index goes so the partial-unique replacement below can take over.
        await _drop_index_if_present(workflows_collection, "slug_public_idx")

        # Create all workflow indexes concurrently
        await asyncio.gather(
            # Primary compound index for user workflows with sorting (most critical)
            workflows_collection.create_index([("user_id", 1), ("created_at", -1)]),
            # For activation status queries
            workflows_collection.create_index([("user_id", 1), ("activated", 1)]),
            # For workflow listing with status and sorting
            workflows_collection.create_index(
                [("user_id", 1), ("activated", 1), ("created_at", -1)]
            ),
            # For execution history and monitoring queries
            workflows_collection.create_index([("user_id", 1), ("last_executed_at", 1)]),
            # For scheduled workflow queries (critical for scheduler)
            workflows_collection.create_index(
                [
                    ("activated", 1),
                    ("trigger_config.type", 1),
                    ("trigger_config.enabled", 1),
                ]
            ),
            workflows_collection.create_index(
                [
                    ("user_id", 1),
                    ("activated", 1),
                    ("trigger_config.type", 1),
                    ("trigger_config.enabled", 1),
                ]
            ),
            # Compound index for scheduled workflows with next run time
            workflows_collection.create_index(
                [
                    ("activated", 1),
                    ("trigger_config.type", 1),
                    ("trigger_config.enabled", 1),
                    ("trigger_config.next_run", 1),
                ]
            ),
            # For workflow execution status queries
            workflows_collection.create_index([("user_id", 1), ("total_executions", 1)]),
            workflows_collection.create_index([("user_id", 1), ("successful_executions", 1)]),
            # For workflow search and filtering by title
            workflows_collection.create_index([("user_id", 1), ("title", 1)]),
            # For performance monitoring queries
            workflows_collection.create_index([("user_id", 1), ("updated_at", -1)]),
            # Text search index for workflow content
            workflows_collection.create_index(
                [("title", "text"), ("description", "text"), ("goal", "text")]
            ),
            # For source-based queries (where workflows were created from)
            workflows_collection.create_index([("user_id", 1), ("source", 1)]),
            # Sparse index for workflow steps (only workflows with steps)
            workflows_collection.create_index("steps", sparse=True),
            # Sparse index for composio trigger IDs (for efficient webhook routing)
            workflows_collection.create_index("trigger_config.composio_trigger_ids", sparse=True),
            # Community workflows indexes
            workflows_collection.create_index([("is_public", 1), ("created_at", -1)]),
            workflows_collection.create_index([("created_by", 1)]),
            # Partial unique index to prevent duplicate system workflows per user
            # Only applies to documents where system_workflow_key is set
            workflows_collection.create_index(
                [("user_id", 1), ("system_workflow_key", 1)],
                unique=True,
                partialFilterExpression={"system_workflow_key": {"$type": 2}},
            ),
        )

        # Built outside the gather so a pre-existing duplicate slug only logs a warning
        # instead of crashing startup.
        try:
            await workflows_collection.create_index(
                [("slug", 1)],
                unique=True,
                partialFilterExpression={"is_public": True, "slug": {"$type": 2}},
                name="slug_public_unique_idx",
            )
        except OperationFailure as e:
            log.warning(
                f"{LogTag.MONGO} Failed to create slug_public_unique_idx: . Likely duplicate public slugs in workflows; de-dup and restart.",
                error=str(e),
                error_type=type(e).__name__,
            )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating workflow indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_workflow_execution_indexes() -> None:
    """Create indexes for workflow_executions collection."""
    workflow_executions_collection = get_async_collection("workflow_executions")
    try:
        await asyncio.gather(
            workflow_executions_collection.create_index(
                [("workflow_id", 1), ("user_id", 1), ("started_at", -1)]
            ),
            workflow_executions_collection.create_index([("user_id", 1), ("started_at", -1)]),
            workflow_executions_collection.create_index("execution_id", unique=True),
            workflow_executions_collection.create_index([("workflow_id", 1), ("status", 1)]),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating workflow execution indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_briefing_indexes() -> None:
    """Create indexes for briefings collection: one payload per user/date/kind, found by age to expire."""
    briefings_collection = get_async_collection("briefings")
    try:
        await briefings_collection.create_index(
            [("user_id", 1), ("date", 1), ("kind", 1)],
            unique=True,
            name="user_date_kind_unique",
        )
        # A signed edition URL names only its key: the image route finds the brief by it.
        await briefings_collection.create_index(
            [("edition.key", 1)], unique=True, sparse=True, name="edition_key_unique"
        )
        # Not a TTL index: the retention sweep deletes each brief's edition image with it.
        await briefings_collection.create_index("created_at")
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating briefing indexes",
            error_type=type(e).__name__,
            error=str(e),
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


async def create_payment_indexes() -> None:
    """Create indexes for payment-related collections."""
    payments_collection = get_async_collection("payments")
    plans_collection = get_async_collection("subscription_plans")
    subscriptions_collection = get_async_collection("subscriptions")
    checkout_sessions_collection = get_async_collection("checkout_sessions")
    try:
        # Create payment collection indexes
        await asyncio.gather(
            # Payment indexes - for successful payments only
            payments_collection.create_index("dodo_payment_id", unique=True),
            payments_collection.create_index("dodo_subscription_id", sparse=True),
            payments_collection.create_index("customer_email"),
            payments_collection.create_index("status"),
            payments_collection.create_index([("customer_email", 1), ("created_at", -1)]),
            payments_collection.create_index("webhook_processed_at", sparse=True),
            # Subscription indexes - for active subscriptions only
            subscriptions_collection.create_index("user_id"),
            subscriptions_collection.create_index("dodo_subscription_id", unique=True),
            subscriptions_collection.create_index("product_id"),
            subscriptions_collection.create_index("status"),
            subscriptions_collection.create_index([("user_id", 1), ("status", 1)]),
            subscriptions_collection.create_index([("user_id", 1), ("created_at", -1)]),
            subscriptions_collection.create_index("webhook_processed_at", sparse=True),
            # Checkout session indexes - webhook-race resolution lookups
            checkout_sessions_collection.create_index("session_id", unique=True),
            checkout_sessions_collection.create_index([("user_id", 1), ("created_at", -1)]),
            # Plans indexes
            plans_collection.create_index("is_active"),
            plans_collection.create_index("dodo_product_id", sparse=True),
            plans_collection.create_index([("is_active", 1), ("amount", 1)]),
            plans_collection.create_index([("name", 1), ("duration", 1)]),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating payment indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_processed_webhook_indexes() -> None:
    """
    Create indexes for processed_webhooks collection for idempotency.

    - Unique index for idempotency check
    - TTL index for automatic cleanup
    """
    processed_webhooks_collection = get_async_collection("processed_webhooks")
    try:
        await asyncio.gather(
            # Unique index on webhook_id - required for idempotency
            processed_webhooks_collection.create_index("webhook_id", unique=True),
            # TTL index to auto-delete old records after 30 days
            processed_webhooks_collection.create_index(
                "processed_at",
                expireAfterSeconds=2592000,  # 30 days
            ),
            # A claim with no outcome blocks Dodo's retry for its whole 30-day TTL;
            # the eight attempts span ~27.5h, so stuck ones expire at 48h.
            processed_webhooks_collection.create_index(
                "processed_at",
                expireAfterSeconds=172800,  # 48h
                partialFilterExpression={"status": CLAIMED_STATUS},
                name="claimed_ttl",
            ),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating processed webhook indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_pending_brief_item_indexes() -> None:
    """Index pending_brief_items for the brief's per-user, oldest-first read; drop a month-old one."""
    try:
        pending = get_async_collection("pending_brief_items")
        await pending.create_index([("user_id", 1), ("created_at", 1)])
        await pending.create_index(
            "created_at", expireAfterSeconds=PENDING_BRIEF_ITEM_RETENTION_SECONDS
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating pending brief item indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_scout_indexes() -> None:
    """Index scouts on their per-user business key, unique, and on the recipe each replays; recipes on theirs."""
    scouts = get_async_collection("scouts")
    try:
        await asyncio.gather(
            scouts.create_index([("user_id", 1), ("integration_id", 1)], unique=True),
            scouts.create_index("recipe_id", sparse=True),
            get_async_collection("scout_recipes").create_index(
                [("integration_id", 1), ("tool_fingerprint", 1), ("user_id", 1)], unique=True
            ),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating scout indexes",
            error=str(e),
            error_type=type(e).__name__,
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


async def create_pending_platform_registration_indexes() -> None:
    """
    Create indexes for the pending_platform_registrations collection.

    - Unique on (platform, platform_user_id): one account per handle
    - (user_id, platform): the per-user lookup on connect, link and unlink
    - created_at: the range scan the abandoned-registration sweep runs
    """
    pending_registrations_collection = get_async_collection("pending_platform_registrations")
    try:
        await asyncio.gather(
            pending_registrations_collection.create_index(
                [("platform", 1), ("platform_user_id", 1)], unique=True
            ),
            pending_registrations_collection.create_index([("user_id", 1), ("platform", 1)]),
            pending_registrations_collection.create_index("created_at"),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating pending platform registration indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_playbook_indexes() -> None:
    """Create indexes for the playbooks collection.

    Unique on (workflow_id, user_id): "one active playbook per workflow" is the
    invariant the replay path rests on, and the repository's upsert relies on
    the index to reject the loser of two concurrent first authorings. The same
    index serves the per-run lookup.
    """
    playbooks_collection = get_async_collection("playbooks")
    try:
        await playbooks_collection.create_index([("workflow_id", 1), ("user_id", 1)], unique=True)
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating playbook indexes",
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


async def create_wait_indexes() -> None:
    """Create indexes for the waits collection.

    Unique on (user_id, condition, subject_id, waiter, waiter_id), the key every ask writes
    and every met condition takes by its prefix; a TTL on created_at drops an ask unanswered
    for 7 days.
    """
    waits_collection = get_async_collection("waits")
    try:
        await asyncio.gather(
            waits_collection.create_index(
                [
                    ("user_id", 1),
                    ("condition", 1),
                    ("subject_id", 1),
                    ("waiter", 1),
                    ("waiter_id", 1),
                ],
                unique=True,
            ),
            waits_collection.create_index("created_at", expireAfterSeconds=WAIT_TTL_SECONDS),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating waits indexes",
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


# Atomic backstop behind the application's check-then-create dedup. Extracted
# (not inline) so the contract suite can build this exact spec on a bare
# collection and prove it rejects duplicates while leaving keyless rows alone.
CUSTOM_SERVER_URL_DEDUP_KEYS: IndexKeys = [
    ("created_by", 1),
    ("mcp_config.server_url_normalized", 1),
]
CUSTOM_SERVER_URL_DEDUP_OPTIONS: IndexOptions = {
    "unique": True,
    "name": "custom_url_dedup_unique",
    # $type: string (not $exists) so explicit nulls stay out of the index too —
    # only real keys participate, and keyless rows can never violate it.
    "partialFilterExpression": {
        "source": "custom",
        "mcp_config.server_url_normalized": {"$type": "string"},
    },
}


# One custom connector per creator and provider domain: the backstop behind define_connector's upsert.
CUSTOM_CONNECTOR_DEDUP_KEYS: IndexKeys = [
    ("created_by", 1),
    ("connector_config.provider_domain", 1),
]
CUSTOM_CONNECTOR_DEDUP_OPTIONS: IndexOptions = {
    "unique": True,
    "name": "custom_connector_provider_unique",
    "partialFilterExpression": {"source": "custom", "managed_by": MANAGED_BY_CONNECTOR},
}


async def _create_index_safe(
    collection: AsyncIOMotorCollection[DocumentT],
    keys: IndexKeys,
    **kwargs: Unpack[IndexOptions],
) -> None:
    """
    Create an index safely, handling IndexOptionsConflict gracefully.

    MongoDB raises IndexOptionsConflict (code 85) when an index with the same
    key pattern already exists but with a different name. This is fine - the
    index functionality exists, so we skip silently.
    """
    try:
        await collection.create_index(keys, **kwargs)
    except Exception as e:
        error_str = str(e)
        # IndexOptionsConflict (code 85) - index exists with different name
        if "IndexOptionsConflict" in error_str or "'code': 85" in error_str:
            return  # Silently skip - equivalent index already exists
        raise


async def _drop_unfiltered_slot_index(collection: AsyncIOMotorCollection[DocumentT]) -> None:
    """Drop the single-admin era's unique slot index, which admits only one slotless member row."""
    async for raw in collection.list_indexes():
        index: _IndexSpec = cast("_IndexSpec", raw)
        if dict(index["key"]) == {"slot": 1} and "partialFilterExpression" not in index:
            await collection.drop_index(index["name"])


async def _backfill_bootstrap_admin_role() -> None:
    """Make the single-admin era's account an admin; idempotent, a no-op once its role is set."""
    admin = await local_credentials_repository.get_admin()
    if admin is None:
        return
    if await user_repository.set_role_if_unset(admin.user_id, InstanceRole.ADMIN):
        log.info(f"{LogTag.MONGO} Backfilled the instance administrator role")


async def create_local_credential_indexes() -> None:
    """Create indexes for auth_credentials collection (local auth mode)."""
    collection = get_async_collection("auth_credentials")
    try:
        await _drop_unfiltered_slot_index(collection)
        await asyncio.gather(
            # One credential per user — session lookups resolve by user_id.
            _create_index_safe(collection, "user_id", unique=True),
            # The bootstrap gate: only the first account's row carries slot=admin,
            # so concurrent first signups race in Mongo instead of a
            # check-then-create that two requests can both pass.
            _create_index_safe(
                collection,
                "slot",
                unique=True,
                partialFilterExpression={"slot": {"$exists": True}},
            ),
        )
        await _backfill_bootstrap_admin_role()
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating local credential indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_local_invite_indexes() -> None:
    """Create indexes for auth_invites collection (local auth mode)."""
    collection = get_async_collection("auth_invites")
    try:
        # Redemption looks an invite up by its token digest; two invites never share one.
        await _create_index_safe(collection, "token_hash", unique=True)
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating local invite indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_instance_settings_indexes() -> None:
    """Create indexes for instance_settings collection."""
    collection = get_async_collection("instance_settings")
    try:
        await asyncio.gather(
            # Business-key lookup (e.g. key="secrets"); one doc per key.
            _create_index_safe(collection, "key", unique=True),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating instance settings indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_composio_toolkit_indexes() -> None:
    """Create indexes for composio_toolkits collection."""
    collection = get_async_collection("composio_toolkits")
    try:
        # One definition per slug; the insert race between two adders resolves on this.
        await _create_index_safe(collection, "slug", unique=True)
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating composio toolkit indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_provider_credential_indexes() -> None:
    """Create indexes for provider_credentials collection."""
    collection = get_async_collection("provider_credentials")
    try:
        await asyncio.gather(
            # One credential document per provider; upserts race on this key.
            _create_index_safe(collection, "provider", unique=True),
        )
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating provider credential indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_integration_indexes() -> None:
    """Create integrations collection indexes for marketplace browsing and filtering."""
    integrations_collection = get_async_collection("integrations")
    # The dedup backfill must land before the unique index below: a legacy row
    # without the key is invisible to the partial filter, so backfilling first
    # (conflict losers stay keyless) keeps the index build from ever failing.
    await _backfill_custom_server_url_keys()
    try:
        await asyncio.gather(
            # Primary unique index on integration_id
            _create_index_safe(
                integrations_collection,
                "integration_id",
                unique=True,
                name="integration_id_unique",
            ),
            # Source filtering (platform vs custom)
            _create_index_safe(integrations_collection, "source", name="source_1"),
            # Category filtering for marketplace browsing
            _create_index_safe(integrations_collection, "category", name="category_1"),
            # Featured integrations display
            _create_index_safe(
                integrations_collection,
                [("is_featured", 1), ("display_priority", -1)],
                name="featured_priority",
            ),
            # Public custom integrations for marketplace
            _create_index_safe(
                integrations_collection,
                [("source", 1), ("is_public", 1), ("created_at", -1)],
                name="source_public_created",
            ),
            # Creator lookup for custom integrations
            _create_index_safe(
                integrations_collection,
                "created_by",
                sparse=True,
                name="created_by_sparse",
            ),
            # Text search for integration discovery
            _create_index_safe(
                integrations_collection,
                [("name", "text"), ("description", "text")],
                name="text_search",
            ),
            # Community marketplace listing (public integrations sorted by popularity)
            _create_index_safe(
                integrations_collection,
                [("is_public", 1), ("clone_count", -1), ("published_at", -1)],
                name="public_popular",
            ),
            # Slug-based lookup for public integrations (sparse: only published have slugs)
            _create_index_safe(
                integrations_collection,
                "slug",
                sparse=True,
                name="slug_sparse",
            ),
            # One custom server URL per creator: the atomic backstop behind the
            # application's check-then-create dedup (spec shared with the
            # contract suite — see CUSTOM_SERVER_URL_DEDUP_* above).
            _create_index_safe(
                integrations_collection,
                CUSTOM_SERVER_URL_DEDUP_KEYS,
                **CUSTOM_SERVER_URL_DEDUP_OPTIONS,
            ),
            _create_index_safe(
                integrations_collection,
                CUSTOM_CONNECTOR_DEDUP_KEYS,
                **CUSTOM_CONNECTOR_DEDUP_OPTIONS,
            ),
        )

        # Backfill slugs for existing public integrations that don't have one
        await _backfill_integration_slugs()

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating integration indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def _backfill_custom_server_url_keys() -> None:
    """Populate the dedup key on custom integrations missing it.

    First writer (by _id) wins a contested key; losers stay keyless so
    they are excluded from the partial unique index — no data loss, and the
    index build can never fail on legacy duplicates. Keyless rows are still
    fully functional (found by id); only URL-dedup skips them.
    """
    integrations_collection = get_async_collection("integrations")
    try:
        total_backfilled = 0
        # Batches in _id order (insertion order, so the oldest row claims a key first): a row
        # that stays keyless (no usable URL, a connector, a contested key's loser) is seen
        # once, never re-queried.
        last_id: object | None = None
        while True:
            query: dict[str, object] = {
                "source": "custom",
                "mcp_config.server_url_normalized": {"$exists": False},
            }
            if last_id is not None:
                query["_id"] = {"$gt": last_id}
            raw_batch = (
                await integrations_collection.find(
                    query,
                    {
                        "integration_id": 1,
                        "created_by": 1,
                        "mcp_config.server_url": 1,
                    },
                )
                .sort("_id", 1)
                .to_list(SERVER_URL_BACKFILL_BATCH_SIZE)
            )
            if not raw_batch:
                break
            batch = [_ServerUrlBackfillRow.model_validate(raw) for raw in raw_batch]
            last_id = batch[-1].id
            for doc in batch:
                mcp_config = doc.mcp_config or _McpConfigProjection()
                key = dedup_server_url_key(mcp_config.server_url or "")
                if not key:
                    continue
                claimed = await integrations_collection.find_one(
                    {
                        "source": "custom",
                        "created_by": doc.created_by,
                        "mcp_config.server_url_normalized": key,
                    },
                    {"_id": 1},
                )
                if claimed is not None:
                    continue
                await integrations_collection.update_one(
                    {"integration_id": doc.integration_id},
                    {"$set": {"mcp_config.server_url_normalized": key}},
                )
                total_backfilled += 1

        if total_backfilled:
            log.info(
                f"{LogTag.MONGO} Server-URL dedup-key backfill complete",
                total_backfilled=total_backfilled,
            )
    except Exception as e:
        log.warning(
            f"{LogTag.MONGO} Server-URL dedup-key backfill failed (non-fatal)",
            error=str(e),
            error_type=type(e).__name__,
        )


async def _backfill_integration_slugs() -> None:
    """Populate slug field for public integrations missing it."""
    integrations_collection = get_async_collection("integrations")
    try:
        total_backfilled = 0
        while True:
            cursor = integrations_collection.find(
                {"is_public": True, "slug": {"$exists": False}},
                {"integration_id": 1, "name": 1, "category": 1},
            )
            docs: list[_SlugBackfillDoc] = cast(
                list[_SlugBackfillDoc], await cursor.to_list(length=500)
            )
            if not docs:
                break

            log.info(
                f"{LogTag.MONGO} Backfilling slugs for public integrations", docs_count=len(docs)
            )
            for doc in docs:
                slug = await integration_repository.ensure_unique_slug(
                    name=doc.get("name", ""),
                    category=doc.get("category", "custom"),
                    integration_id=doc["integration_id"],
                )
                await integrations_collection.update_one(
                    {"integration_id": doc["integration_id"]},
                    {"$set": {"slug": slug}},
                )
            total_backfilled += len(docs)

        if total_backfilled:
            log.info(
                f"{LogTag.MONGO} Slug backfill complete: integrations updated",
                total_backfilled=total_backfilled,
            )
    except Exception as e:
        log.warning(
            f"{LogTag.MONGO} Slug backfill failed (non-fatal)",
            error=str(e),
            error_type=type(e).__name__,
        )


async def create_user_integration_indexes() -> None:
    """
    Create indexes for user_integrations collection.

    Query patterns:
    - Get all integrations for a user
    - Get user's connected integrations only
    - Check if user has added a specific integration
    """
    user_integrations_collection = get_async_collection("user_integrations")
    try:
        await asyncio.gather(
            # Primary compound index for user's integrations
            _create_index_safe(
                user_integrations_collection,
                [("user_id", 1), ("integration_id", 1)],
                unique=True,
                name="user_integration_unique",
            ),
            # User's integrations with status filtering
            _create_index_safe(
                user_integrations_collection,
                [("user_id", 1), ("status", 1), ("created_at", -1)],
                name="user_status_created",
            ),
            # Recent additions lookup
            _create_index_safe(
                user_integrations_collection,
                [("user_id", 1), ("created_at", -1)],
                name="user_created",
            ),
            # Connected integrations only (for tool loading)
            _create_index_safe(
                user_integrations_collection,
                [("user_id", 1), ("status", 1)],
                name="user_status",
            ),
            # Everyone who added one integration (user_ids_with_integration): equality, then the distinct key
            _create_index_safe(
                user_integrations_collection,
                [("integration_id", 1), ("user_id", 1)],
                name="integration_users",
            ),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating user integration indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_user_instructions_indexes() -> None:
    """
    Create indexes for user_instructions collection.

    Query patterns:
    - Read or write one scope: user_id + scope (unique; also the revision guard's collision)
    - List all of a user's instructions for the prompt and the projections
    """
    user_instructions_collection = get_async_collection("user_instructions")
    try:
        await _create_index_safe(
            user_instructions_collection,
            [("user_id", 1), ("scope", 1)],
            unique=True,
            name="user_instructions_scope_unique",
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating user instructions indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_device_token_indexes() -> None:
    """Create indexes for device_tokens collection for push notifications."""
    device_tokens_collection = get_async_collection("device_tokens")
    try:
        await asyncio.gather(
            # Primary lookup by user
            device_tokens_collection.create_index("user_id"),
            # Unique token constraint
            device_tokens_collection.create_index("token", unique=True),
            # For active token queries
            device_tokens_collection.create_index([("user_id", 1), ("is_active", 1)]),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating device token indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_bot_session_indexes() -> None:
    """Create indexes for bot_sessions collection for optimal query performance and automatic cleanup."""
    bot_sessions_collection = get_async_collection("bot_sessions")
    try:
        await asyncio.gather(
            # Unique session key index (critical for session lookup)
            bot_sessions_collection.create_index("session_key", unique=True),
            # Compound index for platform user lookups
            bot_sessions_collection.create_index([("platform", 1), ("platform_user_id", 1)]),
            # Conversation ID index for conversation-based queries
            bot_sessions_collection.create_index("conversation_id"),
            # TTL index for automatic session cleanup after 30 days (2,592,000 seconds)
            bot_sessions_collection.create_index(
                "updated_at",
                expireAfterSeconds=2592000,  # 30 days
            ),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating bot session indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise


async def create_installed_skills_indexes() -> None:
    """
    Create indexes for skills collection (flat schema).

    Query patterns:
    - Duplicate detection: user_id + name + target (unique)
    - Agent skills: enabled + target + $or[user_id, "system"] (get_skills_for_agent)
    - User listing: user_id + installed_at (list_skills)
    """
    skills_collection = get_async_collection("skills")
    try:
        await asyncio.gather(
            # Unique: one skill per name per target per user
            _create_index_safe(
                skills_collection,
                [
                    ("user_id", 1),
                    ("name", 1),
                    ("target", 1),
                ],
                unique=True,
                name="user_skill_name_target_unique",
            ),
            # Skills for an agent: target + enabled + user_id
            # Supports the unified $or query in get_skills_for_agent
            _create_index_safe(
                skills_collection,
                [
                    ("target", 1),
                    ("enabled", 1),
                    ("user_id", 1),
                ],
                name="target_enabled_user",
            ),
            # List all user skills sorted by install date
            _create_index_safe(
                skills_collection,
                [("user_id", 1), ("installed_at", -1)],
                name="user_installed_at",
            ),
        )

    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating installed_skills indexes",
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
    (user_id, created_at desc) to serve that query without a scan.
    """
    browser_tasks_collection = get_async_collection("browser_tasks")
    try:
        await browser_tasks_collection.create_index([("user_id", 1), ("created_at", -1)])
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


async def create_briefing_state_indexes() -> None:
    """Index briefing_state on user_id, unique: every write upserts the user's one row."""
    try:
        await get_async_collection("briefing_state").create_index("user_id", unique=True)
    except Exception as e:
        log.error(
            f"{LogTag.MONGO} Error creating briefing state indexes",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise
