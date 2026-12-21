"""Repro: "clear all memory" does not clear a fact whose ingestion was already in flight.

Runs the REAL memory_engine.retain and memory_engine.delete_all against real Postgres through the
contract suite's pg_engine/make_user fixtures. Stubbed at their seams: the extraction LLM call,
which parks until the wipe has finished (the seconds a real extraction takes), the embedding
model, the plan lookup and the VFS sync.
Run: copy into apps/api/tests/contracts/postgres/ and `mise test:one:services` it.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.contracts.postgres.conftest import MakeUser

from app.constants.memory import MemoryKind, MemoryShelfLife, MemorySourceType
from app.db.tables.memory import MemoryRecord
from app.memory.engine import memory_engine
from app.memory.schemas import ExtractedFact, ExtractedMemoryBatch
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

INGESTION = "app.memory.ingestion"


async def _live_memories(engine: AsyncEngine, user_id: str) -> int:
    async with AsyncSession(engine) as session:
        return (
            await session.execute(
                select(func.count())
                .select_from(MemoryRecord)
                .where(MemoryRecord.user_id == user_id)
            )
        ).scalar_one()


async def test_a_wipe_leaves_nothing_behind_even_when_an_ingestion_was_running(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    user_id = await make_user(new_object_id())
    wiped = asyncio.Event()
    reached_extraction = asyncio.Event()

    async def extraction_that_outlives_the_wipe(*_: object, **__: object) -> ExtractedMemoryBatch:
        reached_extraction.set()
        await wiped.wait()
        return ExtractedMemoryBatch(
            facts=[
                ExtractedFact(
                    content="Sam works at Acme.",
                    shelf_life=MemoryShelfLife.DURABLE,
                    category_path="work",
                    kind=MemoryKind.FACT,
                    importance=0.8,
                )
            ]
        )

    with (
        patch(f"{INGESTION}.extract_memories", extraction_that_outlives_the_wipe),
        patch(
            f"{INGESTION}.embed_batch",
            AsyncMock(side_effect=lambda texts: [[0.1] * 1536] * len(texts)),
        ),
        patch(f"{INGESTION}.payment_service.get_cached_plan_type", AsyncMock(return_value="pro")),
        patch(f"{INGESTION}.schedule_consolidation", AsyncMock()),
        patch("app.memory.management.schedule_memory_vfs_sync", MagicMock()),
        patch(f"{INGESTION}.schedule_memory_vfs_sync", MagicMock(), create=True),
    ):
        ingestion = asyncio.create_task(
            memory_engine.retain(
                user_id,
                [{"role": "user", "content": "I work at Acme."}],
                source_type=MemorySourceType.CONVERSATION,
            )
        )
        await reached_extraction.wait()
        await memory_engine.delete_all(user_id)
        wiped.set()
        await ingestion

    left = await _live_memories(pg_engine, user_id)
    print(f"memories after the user cleared all memory and the running ingestion finished: {left}")
    assert left == 0
