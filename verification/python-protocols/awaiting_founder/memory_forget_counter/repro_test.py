"""Repro: forgetting one live fact twice at once takes two off the free-plan cap counter.

Runs the REAL memory management.forget_memory against real Postgres and Redis through the contract
suite's pg_engine fixture. Only the follow-ups that touch no counter (document rewrite, VFS sync,
cache drop) are stubbed.
Run: copy into apps/api/tests/contracts/postgres/ and `mise test:one:services` it.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import ensure_postgres_user

from app.constants.memory import MemoryKind, MemorySourceType
from app.db.tables.memory import MemoryRecord
from app.memory import cap_counter, pg_store
from app.memory.management import forget_memory

pytestmark = pytest.mark.usefixtures("pg_engine")

USER = "507f1f77bcf86cd799439011"
MANAGEMENT = "app.memory.management"


async def test_two_forgets_of_one_fact_decrement_the_cap_counter_once(
    pg_engine: AsyncEngine,
) -> None:
    await ensure_postgres_user(pg_engine, USER)
    [fact] = await pg_store.insert_memories(
        [
            MemoryRecord(
                user_id=USER,
                kind=MemoryKind.FACT.value,
                content="works at A",
                category_path="work",
                source_type=MemorySourceType.CONVERSATION.value,
            )
        ]
    )
    await cap_counter.set_cached_live_count(USER, 5)

    with (
        patch(f"{MANAGEMENT}._reconsolidate_documents", AsyncMock()),
        patch(f"{MANAGEMENT}.schedule_memory_vfs_sync", MagicMock()),
        patch(f"{MANAGEMENT}.invalidate_user_memory_caches", AsyncMock()),
    ):
        results = await asyncio.gather(
            forget_memory(USER, str(fact.id), "twice"), forget_memory(USER, str(fact.id), "twice")
        )

    counter = await cap_counter.get_cached_live_count(USER)
    print(
        f"forgets answered {results}; cap counter after (5 before, one fact forgotten): {counter}"
    )
    assert counter == 4
