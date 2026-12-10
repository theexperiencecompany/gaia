"""The migration tool's writes against the real schema: what its COPY and upsert paths hand Postgres."""

from __future__ import annotations

from datetime import UTC, datetime

from bson import ObjectId
from gaia_db_migration import load
from gaia_db_migration.mapping import SPECS
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_user

from shared.py.ids import new_object_id

CONVERSATIONS = next(spec for spec in SPECS if spec.collection == "conversations")


def _stored_conversation(user_id: str, conversation_id: str) -> dict[str, object]:
    """Return a conversation as a v0.9.0 self-host stored it: a head with log state, no derived columns."""
    return {
        "_id": ObjectId(),
        "conversation_id": conversation_id,
        "description": "New Chat",
        "is_system_generated": False,
        "is_unread": False,
        "source": "web",
        "is_onboarding_demo": False,
        "user_id": user_id,
        "artifacts": [],
        "createdAt": "2026-12-09T03:04:47.493170+00:00",
        "updatedAt": datetime(2026, 12, 9, 3, 4, 47, tzinfo=UTC),
        "log_head": 3,
        "outbox": {},
        "state": {
            "head": 3,
            "settled_through": 1,
            "stopped_through": 0,
            "unsettled_waking": [],
            "comms": "idle",
            "open_reply": None,
            "open_reply_seq": None,
            "work": [],
            "finished_work": [],
            "unsettled_fires": [],
            "approvals_asked": 0,
            "amended_approvals": [],
        },
        "runner": None,
        "runner_epoch": 1,
    }


async def test_an_upserted_conversation_gets_its_generated_columns_from_its_state(
    pg_engine: AsyncEngine,
) -> None:
    user_id, conversation_id = new_object_id(), "2ee46406-d198-46c4-9701-421defc8d9ff"
    await ensure_postgres_user(pg_engine, user_id)
    rows = CONVERSATIONS.move(_stored_conversation(user_id, conversation_id)).rows["conversations"]

    async with pg_engine.begin() as connection:
        await load.upsert(
            connection, "conversations", rows, key="conversation_id", absent=load.Absent.KEEP
        )

    async with pg_engine.connect() as connection:
        stored = (
            await connection.execute(
                text(
                    "SELECT comms, has_work, has_unsettled_waking, awaiting_approval"
                    " FROM conversations WHERE conversation_id = :c"
                ),
                {"c": conversation_id},
            )
        ).one()
    assert tuple(stored) == ("idle", False, False, False)


async def test_a_transfer_load_leaves_the_rollback_change_log_empty(pg_engine: AsyncEngine) -> None:
    """Rows the transfer loads predate cutover, so neither its COPY nor its upsert is a change to roll back."""
    user_id, conversation_id = new_object_id(), "7c0f4a52-3a8e-4d55-9a37-6f1c2b9e0d41"
    await ensure_postgres_user(pg_engine, user_id)
    rows = CONVERSATIONS.move(_stored_conversation(user_id, conversation_id)).rows["conversations"]

    async with pg_engine.begin() as connection:
        await load.copy(connection, "conversations", rows)
        await load.upsert(
            connection, "conversations", rows, key="conversation_id", absent=load.Absent.KEEP
        )

    async with pg_engine.connect() as connection:
        logged = (
            await connection.execute(
                text("SELECT count(*) FROM row_changes WHERE table_name = 'conversations'")
            )
        ).scalar_one()
    assert logged == 0


async def test_a_load_with_a_deferred_reference_pending_commits(pg_engine: AsyncEngine) -> None:
    """Regression: tools loaded before their integration left a deferred check that blocked re-enabling triggers."""
    integration_id = f"it-{new_object_id()}"
    tools = [{"integration_id": integration_id, "position": 0, "name": "search"}]
    integration = {
        "integration_id": integration_id,
        "name": "Search",
        "description": "Finds things",
        "category": "productivity",
        "managed_by": "mcp",
    }

    async with pg_engine.begin() as connection:
        await load.copy(connection, "integration_tools", tools)
        await load.copy(connection, "integrations", [integration])

    async with pg_engine.connect() as connection:
        stored = (
            await connection.execute(
                text("SELECT count(*) FROM integration_tools WHERE integration_id = :i"),
                {"i": integration_id},
            )
        ).scalar_one()
    assert stored == 1
