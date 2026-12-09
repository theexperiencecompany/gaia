"""The row triggers on real Postgres: updated_at stamps itself, and a delete leaves a rollback tombstone."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Column, DateTime, MetaData, Table, Text, delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.pool import NullPool

import app.db.postgresql as postgresql_module
from app.db.tables.rollback_log import RowTombstoneRow, attach_trigger, detach_trigger
from app.db.tables.touch import drop_touch_trigger, touch_trigger

LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)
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


async def _tombstones(connection: AsyncConnection) -> list[tuple[object, ...]]:
    query = (
        select(RowTombstoneRow.id, RowTombstoneRow.user_id)
        .where(RowTombstoneRow.table_name == SCRATCH.name)
        .order_by(RowTombstoneRow.id)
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


async def test_a_delete_leaves_a_tombstone_naming_the_document_and_owner(
    scratch: AsyncConnection,
) -> None:
    await scratch.execute(text(attach_trigger(SCRATCH.name, "doc_id")))

    await scratch.execute(delete(SCRATCH))

    assert await _tombstones(scratch) == [("d1", "u1"), ("d2", None)]


async def test_a_log_attached_without_a_column_names_the_id_column(
    scratch: AsyncConnection,
) -> None:
    await scratch.execute(
        text("CREATE TABLE trigger_scratch_ids (id text PRIMARY KEY, user_id text)")
    )
    await scratch.execute(text("INSERT INTO trigger_scratch_ids VALUES ('x1', 'u9')"))
    await scratch.execute(text(attach_trigger("trigger_scratch_ids")))

    await scratch.execute(text("DELETE FROM trigger_scratch_ids"))

    tombstones = await scratch.execute(
        select(RowTombstoneRow.id, RowTombstoneRow.user_id).where(
            RowTombstoneRow.table_name == "trigger_scratch_ids"
        )
    )
    assert [tuple(row) for row in tombstones] == [("x1", "u9")]


async def test_a_detached_log_records_no_delete(scratch: AsyncConnection) -> None:
    await scratch.execute(text(attach_trigger(SCRATCH.name, "doc_id")))
    await scratch.execute(text(detach_trigger(SCRATCH.name)))

    await scratch.execute(delete(SCRATCH))

    assert await _tombstones(scratch) == []
