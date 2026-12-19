"""The row triggers on real Postgres: updated_at stamps itself, and the rollback log names every write.

The change log is what export-back reads, so its read runs here too, against the real schema and
the triggers the migration attached.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

from gaia_db_migration import load
from gaia_db_migration.export_back import changed_and_deleted, exporters
from gaia_db_migration.load import DocumentKey
import pytest
from sqlalchemy import Column, DateTime, MetaData, Table, Text, delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.pool import NullPool
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser

import app.db.postgresql as postgresql_module
from app.db.repositories.todos import TodosRepository
from app.db.tables.rollback_log import RowChangeRow, attach_trigger, detach_trigger
from app.db.tables.touch import drop_touch_trigger, touch_trigger
from app.models.todo_models import TodoDocument
from app.models.trigger_subscription_models import (
    SubscriptionAction,
    SubscriptionResolution,
    TriggerSubscription,
)

LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)
OWNER = "6812f0b3c9a14e2b7d5a9e01"
OTHER_OWNER = "6812f0b3c9a14e2b7d5a9e02"
scratch_metadata = MetaData()
SCRATCH = Table(
    "trigger_scratch",
    scratch_metadata,
    Column("doc_id", Text, primary_key=True),
    Column("user_id", Text),
    Column("note", Text),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


@pytest.fixture
async def scratch(pg_engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """Return a connection holding a table that carries no trigger yet, outside the plan recorder."""
    engine = postgresql_module.create_postgres_engine(
        pg_engine.url.render_as_string(hide_password=False), poolclass=NullPool
    )
    async with engine.connect() as connection:
        await connection.run_sync(scratch_metadata.create_all)
        await connection.execute(
            SCRATCH.insert(),
            [
                {"doc_id": "d1", "user_id": "u1", "note": "a", "updated_at": LONG_AGO},
                {"doc_id": "d2", "user_id": None, "note": "b", "updated_at": LONG_AGO},
            ],
        )
        await connection.commit()
        yield connection
        await connection.rollback()
        await connection.run_sync(scratch_metadata.drop_all)
        await connection.commit()
    await engine.dispose()


async def _updated_at(connection: AsyncConnection, doc_id: str) -> datetime:
    query = select(SCRATCH.c.updated_at).where(SCRATCH.c.doc_id == doc_id)
    return (await connection.execute(query)).scalar_one()


async def _touch_d1(connection: AsyncConnection) -> None:
    await connection.execute(update(SCRATCH).where(SCRATCH.c.doc_id == "d1").values(note="changed"))


async def _logged(
    connection: AsyncConnection, table: str = SCRATCH.name
) -> list[tuple[object, ...]]:
    query = (
        select(RowChangeRow.id, RowChangeRow.user_id)
        .where(RowChangeRow.table_name == table)
        .order_by(RowChangeRow.id, RowChangeRow.user_id)
    )
    return [tuple(row) for row in await connection.execute(query)]


async def test_an_update_that_leaves_updated_at_alone_stamps_it(scratch: AsyncConnection) -> None:
    await scratch.execute(text(touch_trigger(SCRATCH.name)))
    await scratch.execute(text(touch_trigger(SCRATCH.name)))

    await _touch_d1(scratch)

    assert await _updated_at(scratch, "d1") > LONG_AGO
    assert await _updated_at(scratch, "d2") == LONG_AGO


async def test_an_update_that_sets_updated_at_keeps_its_own_value(scratch: AsyncConnection) -> None:
    await scratch.execute(text(touch_trigger(SCRATCH.name)))
    backdated = datetime(2021, 6, 1, tzinfo=UTC)

    await scratch.execute(
        update(SCRATCH).where(SCRATCH.c.doc_id == "d1").values(note="x", updated_at=backdated)
    )

    assert await _updated_at(scratch, "d1") == backdated


async def test_a_dropped_touch_trigger_stamps_nothing(scratch: AsyncConnection) -> None:
    await scratch.execute(text(touch_trigger(SCRATCH.name)))
    await scratch.execute(text(drop_touch_trigger(SCRATCH.name)))

    await _touch_d1(scratch)

    assert await _updated_at(scratch, "d1") == LONG_AGO


async def test_a_delete_logs_the_document_and_owner(scratch: AsyncConnection) -> None:
    await scratch.execute(text(attach_trigger(SCRATCH.name, "doc_id")))

    await scratch.execute(delete(SCRATCH))

    assert await _logged(scratch) == [("d1", "u1"), ("d2", None)]


async def test_an_insert_logs_its_document(scratch: AsyncConnection) -> None:
    await scratch.execute(text(attach_trigger(SCRATCH.name, "doc_id")))

    await scratch.execute(SCRATCH.insert().values(doc_id="d3", user_id="u3", note="c"))

    assert await _logged(scratch) == [("d3", "u3")]


async def test_an_update_moving_a_row_logs_both_documents(scratch: AsyncConnection) -> None:
    await scratch.execute(text(attach_trigger(SCRATCH.name, "doc_id")))

    await scratch.execute(update(SCRATCH).where(SCRATCH.c.doc_id == "d1").values(doc_id="d9"))

    assert await _logged(scratch) == [("d1", "u1"), ("d9", "u1")]


async def test_writes_to_one_document_in_one_transaction_log_it_once(
    scratch: AsyncConnection,
) -> None:
    await scratch.execute(text(attach_trigger(SCRATCH.name, "doc_id")))

    await _touch_d1(scratch)
    await _touch_d1(scratch)

    assert await _logged(scratch) == [("d1", "u1")]


async def test_a_log_attached_without_a_column_names_the_id_column(
    scratch: AsyncConnection,
) -> None:
    await scratch.execute(
        text("CREATE TABLE trigger_scratch_ids (id text PRIMARY KEY, user_id text)")
    )
    await scratch.execute(text("INSERT INTO trigger_scratch_ids VALUES ('x1', 'u9')"))
    await scratch.execute(text(attach_trigger("trigger_scratch_ids")))

    await scratch.execute(text("DELETE FROM trigger_scratch_ids"))

    assert await _logged(scratch, "trigger_scratch_ids") == [("x1", "u9")]


async def test_a_detached_log_records_no_write(scratch: AsyncConnection) -> None:
    await scratch.execute(text(attach_trigger(SCRATCH.name, "doc_id")))
    await scratch.execute(text(detach_trigger(SCRATCH.name)))

    await _touch_d1(scratch)
    await scratch.execute(delete(SCRATCH))

    assert await _logged(scratch) == []


@pytest.fixture
async def todos(make_user: MakeUser) -> TodosRepository:
    await make_user(OWNER)
    return TodosRepository()


async def _watched_todo(todos: TodosRepository) -> tuple[str, str]:
    created = await todos.create(
        TodoDocument(
            user_id=OWNER,
            title="Watch mail",
            trigger_subscriptions=[
                TriggerSubscription(
                    trigger_name="gmail_new_message",
                    action=SubscriptionAction.EXECUTE,
                    resolution=SubscriptionResolution.ACCOUNT,
                )
            ],
        )
    )
    return created.id, created.trigger_subscriptions[0].id


async def _now(engine: AsyncEngine) -> datetime:
    async with engine.connect() as connection:
        return (await connection.execute(select(func.clock_timestamp()))).scalar_one()


async def _export_back_reads(
    engine: AsyncEngine, parent_name: str, since: datetime
) -> tuple[set[DocumentKey], set[DocumentKey]]:
    parent = load.table(parent_name)
    key = [parent.c[name] for name in load.document_key(parent)]
    async with engine.connect() as connection:
        return await changed_and_deleted(connection, exporters()[parent_name].tables, key, since)


async def test_a_reference_added_to_an_untouched_todo_marks_it_changed(
    pg_engine: AsyncEngine, todos: TodosRepository
) -> None:
    """Regression: todo_references has no updated_at, so export-back crashed reading it."""
    todo_id, _ = await _watched_todo(todos)
    referenced_id, _ = await _watched_todo(todos)
    since = await _now(pg_engine)

    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO todo_references (todo_id, referenced_todo_id, position)"
                " VALUES (:todo, :referenced, 0)"
            ),
            {"todo": todo_id, "referenced": referenced_id},
        )

    assert await _export_back_reads(pg_engine, "todos", since) == ({(todo_id,)}, set())


async def test_a_watch_gate_skip_marks_its_todo_changed(
    pg_engine: AsyncEngine, todos: TodosRepository
) -> None:
    """Regression: the skip's key was guessed as its own bigint id, failing the read's UNION."""
    todo_id, watch_id = await _watched_todo(todos)
    since = await _now(pg_engine)

    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO todo_watch_gate_skips (todo_id, subscription_id, event, at)"
                " VALUES (:todo, :watch, 'mail', now())"
            ),
            {"todo": todo_id, "watch": watch_id},
        )

    assert await _export_back_reads(pg_engine, "todos", since) == ({(todo_id,)}, set())


async def test_a_deleted_todo_is_deleted_not_changed(
    pg_engine: AsyncEngine, todos: TodosRepository
) -> None:
    todo_id, _ = await _watched_todo(todos)
    since = await _now(pg_engine)

    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM todos WHERE id = :todo"), {"todo": todo_id})

    assert await _export_back_reads(pg_engine, "todos", since) == (set(), {(todo_id,)})


async def test_two_owners_of_one_integration_id_are_separate_documents(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> None:
    """Both rows go in one transaction, as a cascade from the integration writes them."""
    for owner in (OWNER, OTHER_OWNER):
        await make_user(owner)
    integration_id = await make_integration("export_back_shared")
    since = await _now(pg_engine)

    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_integrations (user_id, integration_id)"
                " VALUES (:one, :integration), (:other, :integration)"
            ),
            {"one": OWNER, "other": OTHER_OWNER, "integration": integration_id},
        )

    assert await _export_back_reads(pg_engine, "user_integrations", since) == (
        {(OWNER, integration_id), (OTHER_OWNER, integration_id)},
        set(),
    )


async def test_a_write_before_since_is_not_returned(
    pg_engine: AsyncEngine, todos: TodosRepository
) -> None:
    await _watched_todo(todos)
    since = await _now(pg_engine)

    assert await _export_back_reads(pg_engine, "todos", since) == (set(), set())
