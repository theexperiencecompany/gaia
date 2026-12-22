"""The migration tool's writes against the real schema: what its COPY and upsert paths hand Postgres."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import cast
from uuid import uuid4

from bson import ObjectId
from gaia_db_migration import load, transfer
from gaia_db_migration.mapping import SPECS
from gaia_db_migration.mapping.keys import USERS as USER_KEYS
from gaia_db_migration.pipeline import prepare
from gaia_db_migration.references import KeyIndex
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import CollectionSpec
from pymongo.database import Database
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_conversation, ensure_postgres_user

from shared.py.ids import new_object_id

CONVERSATIONS = next(spec for spec in SPECS if spec.collection == "conversations")
USERS = next(spec for spec in SPECS if spec.collection == "users")
NOTIFICATIONS = next(spec for spec in SPECS if spec.collection == "notifications")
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


async def test_a_refused_batch_retried_one_by_one_holds_a_bounded_number_of_locks(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: each retried document staged into its own temp table, and the transaction ran PlanetScale out of locks."""
    monkeypatch.setattr(transfer, "FLUSH_ROWS", 300)
    ids = [f"6a1008534efbb8df2f{n:06x}" for n in range(150)]
    users = [_user(user_id, f"{user_id}@example.com") for user_id in ids]
    users.append(_user(GONE, f"{ids[0]}@example.com"))
    source = cast(
        "Database[RawDocument]",
        {"users": _Collection(users), "auth_credentials": _Collection([])},
    )
    run = transfer.Run(upserted={"users": load.Absent.KEEP})

    async with pg_engine.begin() as connection:
        await transfer.move_collection(connection, source, prepare(USERS, source), run)
        held = (
            await connection.execute(
                text("SELECT count(*) FROM pg_locks WHERE pid = pg_backend_pid()")
            )
        ).scalar_one()

    assert run.counts["users"].retried_batches == 1
    assert run.counts["users"].moved == len(ids)
    assert held < 40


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
        "createdAt": datetime(2026, 12, 9, 3, 4, 47, 493170, tzinfo=UTC),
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


def _notification(user_id: str, notification_id: str) -> RawDocument:
    """Return a stored notification: keyed by its id field, which the table holds as notification_id."""
    return {
        "_id": ObjectId(),
        "id": notification_id,
        "user_id": user_id,
        "created_at": CREATED,
        "updated_at": CREATED,
        "status": "delivered",
        "channels": [{"channel_type": "inapp", "status": "delivered", "delivered_at": CREATED}],
        "original_request": {
            "id": notification_id,
            "user_id": user_id,
            "created_at": CREATED,
            "source": "workflow_completed",
            "content": {"title": "t", "body": "b"},
        },
    }


def _index_for(spec: CollectionSpec, user_id: str, **held: set[tuple[str, ...]]) -> KeyIndex:
    """Every key set spec names, empty unless held (by table name); USERS holds user_id."""
    index = KeyIndex()
    for reference in spec.references:
        index.add(reference.target, held.get(reference.target.table, set()))
    index.add(USER_KEYS, {(user_id,)})
    return index


def _source(collection: str, documents: list[RawDocument]) -> Database[RawDocument]:
    collections = {
        "users": _Collection([]),
        "auth_credentials": _Collection([]),
        collection: _Collection(documents),
    }
    return cast("Database[RawDocument]", collections)


async def _count(engine: AsyncEngine, query: str, **params: object) -> int:
    async with engine.connect() as connection:
        return int((await connection.execute(text(query), params)).scalar_one())


async def test_a_notifications_catch_up_keeps_every_notification_keyed_by_its_id_field(
    pg_engine: AsyncEngine,
) -> None:
    """Regression: settling keyed notifications by _id, so a catch-up deleted all 19,984 and their channels."""
    user_id = new_object_id()
    await ensure_postgres_user(pg_engine, user_id)
    kept = [str(uuid4()) for _ in range(3)]
    documents = [_notification(user_id, notification_id) for notification_id in kept]
    gone = _notification(user_id, str(uuid4()))
    async with pg_engine.begin() as connection:
        await load.copy(connection, "notifications", NOTIFICATIONS.move(gone).rows["notifications"])
    run = transfer.Run(
        upserted={"notifications": load.Absent.DELETE}, index=_index_for(NOTIFICATIONS, user_id)
    )
    source = _source("notifications", documents)

    async with pg_engine.begin() as connection:
        await transfer.move_collection(connection, source, prepare(NOTIFICATIONS, source), run)

    async with pg_engine.connect() as connection:
        stored = await connection.scalars(
            text("SELECT notification_id FROM notifications WHERE user_id = :u"), {"u": user_id}
        )
        assert sorted(stored) == sorted(kept)
    channels = await _count(
        pg_engine,
        "SELECT count(*) FROM notification_channels WHERE notification_id = ANY(:ids)",
        ids=kept,
    )
    assert channels == len(kept)


async def test_a_deferred_link_lands_on_the_row_its_document_moved_into(
    pg_engine: AsyncEngine,
) -> None:
    """user_onboarding is keyed by user_id, a field no user document holds: the link finds the moved row."""
    user_id, conversation_id = A, "b3f9a3c2-5d0e-4c55-8f0e-2a1d9c7e4b10"
    onboarding = {"first_message_conversation_id": conversation_id}
    document = {**_user(user_id, f"{user_id}@example.com"), "onboarding": onboarding}
    run = transfer.Run(index=_index_for(USERS, user_id, conversations={(conversation_id,)}))
    source = _source("users", [document])
    linked = (
        "SELECT count(*) FROM user_onboarding"
        " WHERE user_id = :u AND first_message_conversation_id IS NOT DISTINCT FROM :c"
    )

    # The conversation loads after its user, so the onboarding row goes in with the link null.
    async with pg_engine.begin() as connection:
        await transfer.move_collection(connection, source, prepare(USERS, source), run)
    assert await _count(pg_engine, linked, u=user_id, c=None) == 1
    await ensure_postgres_conversation(pg_engine, conversation_id, user_id)
    async with pg_engine.begin() as connection:
        await transfer.link_deferred(connection, run)

    assert await _count(pg_engine, linked, u=user_id, c=conversation_id) == 1


def test_every_deferred_reference_names_a_column_of_a_single_keyed_table() -> None:
    """A deferred value is taken out of its moved row and linked back by that row's one key column."""
    deferred = [
        (spec.name, reference.deferred_table or spec.tables[0], reference.deferred)
        for spec in SPECS
        for reference in spec.references
        if reference.deferred is not None
    ]
    assert {name for name, _, _ in deferred} == {"users", "conversations", "workflows"}
    for _, table, column in deferred:
        target = load.table(table)
        assert column in target.c
        assert len(target.primary_key.columns) == 1


#: A stored document per spec the guard moves, built for one user, and its table's owner column.
GUARDED: dict[str, tuple[CollectionSpec, Callable[[str], RawDocument], str]] = {
    "users": (USERS, lambda user_id: _user(user_id, f"{user_id}@example.com"), "id"),
    "conversations": (
        CONVERSATIONS,
        lambda user_id: _stored_conversation(user_id, str(uuid4())),
        "user_id",
    ),
    "notifications": (
        NOTIFICATIONS,
        lambda user_id: _notification(user_id, str(uuid4())),
        "user_id",
    ),
}


@pytest.mark.parametrize("name", sorted(GUARDED))
async def test_a_catch_up_settles_by_the_key_of_the_row_each_document_moved_into(
    pg_engine: AsyncEngine, name: str
) -> None:
    """Every document the source holds keeps its row through a deleting settle."""
    spec, stored, owner = GUARDED[name]
    user_id = new_object_id()
    await ensure_postgres_user(pg_engine, user_id)
    run = transfer.Run(
        upserted={spec.tables[0]: load.Absent.DELETE}, index=_index_for(spec, user_id)
    )
    source = _source(spec.collection, [stored(user_id)])

    async with pg_engine.begin() as connection:
        await transfer.move_collection(connection, source, prepare(spec, source), run)

    assert run.counts[spec.name].moved == 1
    table = load.table(spec.tables[0])
    async with pg_engine.connect() as connection:
        held = await connection.scalar(
            select(func.count()).select_from(table).where(table.c[owner] == user_id)
        )
    assert held == 1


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
    tools: list[dict[str, object]] = [
        {"integration_id": integration_id, "position": 0, "name": "search"}
    ]
    integration: dict[str, object] = {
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


class _Settings(_Collection):
    def find_one(self, *_: object) -> None:
        return None


async def _integration_changes_logged(engine: AsyncEngine) -> int:
    async with engine.connect() as connection:
        return (
            await connection.execute(
                text("SELECT count(*) FROM row_changes WHERE table_name = 'integrations'")
            )
        ).scalar_one()


async def test_registering_platform_integrations_leaves_the_rollback_change_log_empty(
    pg_engine: AsyncEngine,
) -> None:
    source = cast(
        "Database[RawDocument]",
        {"instance_settings": _Settings([]), "composio_toolkits": _Collection([])},
    )
    before = await _integration_changes_logged(pg_engine)

    await transfer.seed_platform_integrations(pg_engine, source, transfer.Run())

    assert await _integration_changes_logged(pg_engine) == before
