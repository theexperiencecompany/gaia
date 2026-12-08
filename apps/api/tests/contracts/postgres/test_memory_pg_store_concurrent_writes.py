"""The memory store's version bumps on real Postgres: two concurrent writers never fork a chain or reuse a document version."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.contracts.postgres.conftest import MakeUser

from app.constants.memory import (
    MemoryDocType,
    MemoryKind,
    MemoryRelationType,
    MemorySourceType,
)
from app.db.tables.memory import MemoryRecord
from app.memory import pg_store
from app.memory.pg_store import memories as memories_module

pytestmark = pytest.mark.usefixtures("pg_engine")

USER = "507f1f77bcf86cd799439011"


def _record(content: str) -> MemoryRecord:
    return MemoryRecord(
        user_id=USER,
        kind=MemoryKind.FACT.value,
        content=content,
        category_path="work",
        source_type=MemorySourceType.CONVERSATION.value,
    )


@pytest.mark.regression
async def test_two_writers_superseding_one_memory_leave_a_single_live_head(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    await make_user(USER)
    [root] = await pg_store.insert_memories([_record("works at A")])

    outcomes = await asyncio.gather(
        pg_store.supersede_memory(str(root.id), USER, _record("works at B")),
        pg_store.supersede_memory(
            str(root.id), USER, _record("works at C"), MemoryRelationType.EXTENDS
        ),
    )

    assert sum(outcome is not None for outcome in outcomes) == 1
    async with AsyncSession(pg_engine) as session:
        live = (
            await session.execute(
                select(func.count()).select_from(MemoryRecord).where(MemoryRecord.is_latest)
            )
        ).scalar_one()
        children = (
            await session.execute(
                select(func.count())
                .select_from(MemoryRecord)
                .where(MemoryRecord.parent_id == root.id)
            )
        ).scalar_one()
    assert (live, children) == (1, 1)


async def test_superseding_an_already_superseded_memory_returns_none(make_user: MakeUser) -> None:
    await make_user(USER)
    [root] = await pg_store.insert_memories([_record("works at A")])
    first = await pg_store.supersede_memory(str(root.id), USER, _record("works at B"))

    stale = await pg_store.supersede_memory(str(root.id), USER, _record("works at C"))

    assert first is not None
    assert first.version == 2
    assert stale is None


@pytest.mark.regression
async def test_first_document_write_races_do_not_raise_or_lose_content(
    make_user: MakeUser,
) -> None:
    await make_user(USER)

    rows = await asyncio.gather(
        pg_store.upsert_document(USER, MemoryDocType.USER_MD, "from the agent"),
        pg_store.upsert_document(USER, MemoryDocType.USER_MD, "from the user"),
    )

    final = await pg_store.get_document(USER, MemoryDocType.USER_MD)
    assert final is not None
    assert sorted(row.version for row in rows) == [1, 2]
    assert final.version == 2
    assert final.content == next(row.content for row in rows if row.version == 2)


@pytest.mark.regression
async def test_concurrent_document_rewrites_keep_a_distinct_version_each(
    make_user: MakeUser,
) -> None:
    await make_user(USER)
    await pg_store.upsert_document(USER, MemoryDocType.MEMORY_MD, "v1")

    await asyncio.gather(
        *(pg_store.upsert_document(USER, MemoryDocType.MEMORY_MD, f"edit {n}") for n in range(5))
    )

    final = await pg_store.get_document(USER, MemoryDocType.MEMORY_MD)
    assert final is not None
    assert final.version == 6


async def test_expiry_sweep_retires_every_past_due_row_across_batches(
    make_user: MakeUser, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = "507f1f77bcf86cd799439012"
    await make_user(USER)
    await make_user(other)
    past = datetime.now(UTC) - timedelta(days=1)
    future = datetime.now(UTC) + timedelta(days=1)

    def expiring(owner: str, forget_after: datetime | None) -> MemoryRecord:
        record = _record("a fact")
        record.user_id = owner
        record.forget_after = forget_after
        return record

    due = await pg_store.insert_memories(
        [expiring(USER, past), expiring(USER, past), expiring(other, past)]
        + [expiring(other, past), expiring(USER, past)]
    )
    [not_due, no_expiry] = await pg_store.insert_memories(
        [expiring(USER, future), expiring(USER, None)]
    )
    monkeypatch.setattr(memories_module, "EXPIRY_SWEEP_BATCH_SIZE", 2, raising=False)

    swept = await pg_store.sweep_expired_memories()

    assert {row.memory_id for row in swept} == {str(record.id) for record in due}
    assert len(swept) == len(due)
    async with AsyncSession(pg_engine) as session:
        forgotten = {
            str(memory_id)
            for (memory_id,) in await session.execute(
                select(MemoryRecord.id).where(MemoryRecord.is_forgotten)
            )
        }
    assert forgotten == {str(record.id) for record in due}
    assert str(not_due.id) not in forgotten and str(no_expiry.id) not in forgotten


async def test_the_expiry_sweep_is_served_by_a_partial_index_on_forget_after(
    pg_engine: AsyncEngine,
) -> None:
    async with AsyncSession(pg_engine) as session:
        definition = (
            await session.execute(
                text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_memories_forget_after'")
            )
        ).scalar_one()
    assert "forget_after" in definition and "is_forgotten" in definition
