"""What a conversation's deletion does to the memory learned from it, on real Postgres."""

from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.helpers import ensure_postgres_conversation, ensure_postgres_user

from app.constants.memory import MemoryKind, MemorySourceType
from app.db.tables.memory import MemoryRecord
from app.memory import pg_store

pytestmark = pytest.mark.usefixtures("pg_engine")

USER = "507f1f77bcf86cd799439011"
CHAT = "c-learned-from"
MODEL = "test-model"


def _record(conversation_id: str | None) -> MemoryRecord:
    return MemoryRecord(
        user_id=USER,
        kind=MemoryKind.FACT.value,
        content="works at A",
        category_path="work",
        source_type=MemorySourceType.CONVERSATION.value,
        source_conversation_id=conversation_id,
    )


async def _delete_chat(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM conversations WHERE conversation_id = :id"), {"id": CHAT}
        )


async def _sources(engine: AsyncEngine) -> list[str | None]:
    async with AsyncSession(engine) as session:
        return list(await session.scalars(select(MemoryRecord.source_conversation_id)))


async def test_a_memory_outlives_its_conversation_without_the_link(pg_engine: AsyncEngine) -> None:
    await ensure_postgres_conversation(pg_engine, CHAT, USER)
    await pg_store.insert_memories([_record(CHAT)])
    assert await _sources(pg_engine) == [CHAT]

    await _delete_chat(pg_engine)

    assert await _sources(pg_engine) == [None]


async def test_a_memory_learned_while_its_conversation_was_deleted_is_kept_without_the_link(
    pg_engine: AsyncEngine,
) -> None:
    await ensure_postgres_user(pg_engine, USER)
    [root] = await pg_store.insert_memories([_record(CHAT)])

    revised = await pg_store.supersede_memory(str(root.id), USER, _record(CHAT))

    assert revised is not None
    assert await _sources(pg_engine) == [None, None]
