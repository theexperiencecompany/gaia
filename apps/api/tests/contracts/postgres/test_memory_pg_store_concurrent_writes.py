"""The memory store's version bumps on real Postgres: two concurrent writers never fork a chain or drop a history entry."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.contracts.postgres.conftest import MakeUser

from app.constants.memory import (
    DOCUMENT_HISTORY_LIMIT,
    MemoryDocType,
    MemoryKind,
    MemoryRelationType,
    MemorySourceType,
)
from app.db.tables.memory import MemoryRecord
from app.memory import pg_store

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
    assert [entry["content"] for entry in final.history] == [
        next(row.content for row in rows if row.version == 1)
    ]


@pytest.mark.regression
async def test_concurrent_document_rewrites_keep_version_and_history_in_step(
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
    assert [entry["version"] for entry in final.history] == [5, 4, 3, 2, 1]


async def test_document_history_is_capped_newest_first(make_user: MakeUser) -> None:
    await make_user(USER)
    for n in range(DOCUMENT_HISTORY_LIMIT + 3):
        await pg_store.upsert_document(USER, MemoryDocType.PEOPLE_MD, f"v{n + 1}")

    final = await pg_store.get_document(USER, MemoryDocType.PEOPLE_MD)

    assert final is not None
    assert len(final.history) == DOCUMENT_HISTORY_LIMIT
    assert final.history[0]["version"] == final.version - 1
    assert final.history[0]["content"] == f"v{final.version - 1}"
    assert isinstance(final.history[0]["updated_at"], str)
