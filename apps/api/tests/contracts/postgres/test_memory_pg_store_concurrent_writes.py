"""The memory store on real Postgres: concurrent writers never fork a chain or reuse a version, a write keeps only live conversation links, and the expiry sweep is ordered, bounded and non-blocking."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import ensure_postgres_conversation

from app.constants.memory import (
    MemoryDocType,
    MemoryKind,
    MemoryRelationType,
    MemorySourceType,
)
from app.db.tables.memory import MemoryRecord
from app.memory import pg_store
from app.memory.pg_store import _session as session_module, memories as memories_module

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


LIVE_CHAT = "c-live"
GONE_CHAT = "c-deleted"


def _learned_from(conversation_id: str, owner: str = USER) -> MemoryRecord:
    record = _record("a fact")
    record.user_id = owner
    record.source_conversation_id = conversation_id
    return record


async def test_a_write_keeps_the_link_to_a_live_conversation_and_drops_a_gone_one(
    pg_engine: AsyncEngine,
) -> None:
    await ensure_postgres_conversation(pg_engine, LIVE_CHAT, USER)

    [live, gone] = await pg_store.insert_memories(
        [_learned_from(LIVE_CHAT), _learned_from(GONE_CHAT)]
    )

    assert (live.source_conversation_id, gone.source_conversation_id) == (LIVE_CHAT, None)


async def test_a_write_never_links_to_another_users_conversation(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    other = "507f1f77bcf86cd799439012"
    await ensure_postgres_conversation(pg_engine, LIVE_CHAT, USER)
    await make_user(other)

    [theirs] = await pg_store.insert_memories([_learned_from(LIVE_CHAT, owner=other)])

    assert theirs.source_conversation_id is None


async def test_a_superseding_write_keeps_a_live_link_and_drops_a_gone_one(
    pg_engine: AsyncEngine,
) -> None:
    await ensure_postgres_conversation(pg_engine, LIVE_CHAT, USER)
    [root] = await pg_store.insert_memories([_record("works at A")])

    kept = await pg_store.supersede_memory(str(root.id), USER, _learned_from(LIVE_CHAT))
    assert kept is not None
    dropped = await pg_store.supersede_memory(str(kept.id), USER, _learned_from(GONE_CHAT))

    assert dropped is not None
    assert (kept.source_conversation_id, dropped.source_conversation_id) == (LIVE_CHAT, None)


def _due(owner: str, forget_after: datetime) -> MemoryRecord:
    record = _record("a fact")
    record.user_id = owner
    record.forget_after = forget_after
    return record


async def test_the_expiry_sweep_retires_the_longest_overdue_rows_first(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_user(USER)
    now = datetime.now(UTC)
    newest_first = [_due(USER, now - timedelta(hours=hours)) for hours in (1, 2, 3, 4)]
    rows = await pg_store.insert_memories(newest_first)
    monkeypatch.setattr(memories_module, "EXPIRY_SWEEP_BATCH_SIZE", 2, raising=False)

    swept = await pg_store.sweep_expired_memories()

    first_batch = {row.memory_id for row in swept[:2]}
    assert first_batch == {str(rows[2].id), str(rows[3].id)}


async def test_the_expiry_sweep_commits_no_more_than_one_batch_at_a_time(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    await make_user(USER)
    past = datetime.now(UTC) - timedelta(hours=1)
    await pg_store.insert_memories([_due(USER, past) for _ in range(5)])
    monkeypatch.setattr(memories_module, "EXPIRY_SWEEP_BATCH_SIZE", 2, raising=False)
    transactions = 0
    real_session = session_module.memory_session

    @asynccontextmanager
    async def counting_session() -> AsyncGenerator[AsyncSession]:
        nonlocal transactions
        transactions += 1
        async with real_session() as session:
            yield session

    monkeypatch.setattr(memories_module, "memory_session", counting_session)

    swept = await pg_store.sweep_expired_memories()

    assert (len(swept), transactions) == (5, 3)


async def test_the_expiry_sweep_skips_a_row_another_transaction_holds(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    await make_user(USER)
    past = datetime.now(UTC) - timedelta(hours=1)
    [held, free] = await pg_store.insert_memories([_due(USER, past), _due(USER, past)])

    async with pg_engine.begin() as connection:
        await connection.execute(
            select(MemoryRecord.id).where(MemoryRecord.id == held.id).with_for_update()
        )
        swept = await asyncio.wait_for(pg_store.sweep_expired_memories(), timeout=15)

    assert [row.memory_id for row in swept] == [str(free.id)]
