"""The migration tool's writes against the real schema: what its COPY and upsert paths hand Postgres."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import cast

from bson import ObjectId
from gaia_db_migration import load, transfer
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.pipeline import prepare
from gaia_db_migration.source import RawDocument
from pymongo.database import Database
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_user

from shared.py.ids import new_object_id

CONVERSATIONS = next(spec for spec in SPECS if spec.collection == "conversations")
USERS = next(spec for spec in SPECS if spec.collection == "users")
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
#: Six users in _id order, two per batch; D repeats A's email, so the database refuses it in batch 2.
A, B, C, D, E, F = (f"6a1008534efbb8df2fbab5{n:02d}" for n in range(6))
#: A user the target holds and the source does not.
GONE = "6a1008534efbb8df2fbab599"


class _Cursor:
    def __init__(self, documents: list[RawDocument]) -> None:
        self.documents = documents

    def __iter__(self) -> Iterator[RawDocument]:
        return iter(self.documents)

    def sort(self, field: str, _: int) -> Iterator[RawDocument]:
        return iter(sorted(self.documents, key=lambda document: str(document[field])))


class _Collection:
    def __init__(self, documents: list[RawDocument]) -> None:
        self.documents = documents

    def find(self, *_: object, **__: object) -> _Cursor:
        return _Cursor(self.documents)


def _user(user_id: str, email: str) -> RawDocument:
    return {
        "_id": ObjectId(user_id),
        "email": email,
        "name": "Moved",
        "created_at": CREATED,
        "updated_at": CREATED,
    }


def _source_users() -> Database[RawDocument]:
    users = [_user(user_id, f"{user_id}@example.com") for user_id in (A, B, C, E, F)]
    users.append(_user(D, f"{A}@example.com"))
    collections = {"users": _Collection(users), "auth_credentials": _Collection([])}
    return cast("Database[RawDocument]", collections)


async def _stored_users(engine: AsyncEngine) -> dict[str, tuple[str, str | None]]:
    async with engine.connect() as connection:
        rows = await connection.execute(text("SELECT id, email, name FROM users"))
        return {row.id: (row.email, row.name) for row in rows}


async def _move_users_in_batches_of_two(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, absent: load.Absent
) -> transfer.Run:
    monkeypatch.setattr(transfer, "FLUSH_ROWS", 2)
    source = _source_users()
    run = transfer.Run(upserted={"users": absent})
    async with engine.begin() as connection:
        await transfer.move_collection(connection, source, prepare(USERS, source), run)
    return run


async def test_an_upserted_collection_loads_every_batch_and_deletes_the_absent_once(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: each batch re-created its staging table and deleted the rows earlier batches loaded."""
    for user_id in (A, D, GONE):
        await ensure_postgres_user(pg_engine, user_id)

    run = await _move_users_in_batches_of_two(pg_engine, monkeypatch, load.Absent.DELETE)

    moved = {user_id: (f"{user_id}@example.com", "Moved") for user_id in (A, B, C, E, F)}
    # The database refused D, but the source holds it, so its row stays as the target had it.
    assert await _stored_users(pg_engine) == {**moved, D: (f"{D}@example.com", None)}
    assert [entry.id for entry in run.quarantine.entries] == [D]
    assert "users_email_key" in run.quarantine.entries[0].reason
    assert (run.counts["users"].moved, run.counts["users"].retried_batches) == (5, 1)


async def test_an_upserted_collection_refuses_only_rows_the_source_lacks(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    for user_id in (A, D):
        await ensure_postgres_user(pg_engine, user_id)

    await _move_users_in_batches_of_two(pg_engine, monkeypatch, load.Absent.REFUSE)

    assert set(await _stored_users(pg_engine)) == {A, B, C, D, E, F}
    await ensure_postgres_user(pg_engine, GONE)
    with pytest.raises(load.UnownedRowsError, match="holds 1 rows"):
        await _move_users_in_batches_of_two(pg_engine, monkeypatch, load.Absent.REFUSE)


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
        await load.upsert(connection, "conversations", rows)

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
        await load.upsert(connection, "conversations", rows)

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
