"""What a conversation's deletion does to the memory learned from it, on real Postgres."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from tests.helpers import ensure_postgres_conversation, ensure_postgres_user

from app.constants.memory import MemoryKind, MemorySourceType
from app.db.tables.memory import MemoryConversationChunk, MemoryRecord
from app.db.vector import memory_vectors
from app.db.vector.memory_vectors import ConversationChunk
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


def _chunk(index: int) -> ConversationChunk:
    return ConversationChunk(
        id=f"{USER}:{CHAT}:{index}",
        conversation_id=CHAT,
        date=date(2026, 12, 1),
        content=f"user: turn {index}",
        embedding=[0.5, 0.25],
    )


async def _delete_chat(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM conversations WHERE conversation_id = :id"), {"id": CHAT}
        )


async def _chunks(engine: AsyncEngine) -> int:
    async with AsyncSession(engine) as session:
        return (
            await session.execute(select(func.count()).select_from(MemoryConversationChunk))
        ).scalar_one()


async def _sources(engine: AsyncEngine) -> list[str | None]:
    async with AsyncSession(engine) as session:
        return list(await session.scalars(select(MemoryRecord.source_conversation_id)))


async def test_deleting_a_conversation_deletes_its_verbatim_chunks(pg_engine: AsyncEngine) -> None:
    await ensure_postgres_conversation(pg_engine, CHAT, USER)
    await memory_vectors.upsert_conversation_chunks(USER, MODEL, [_chunk(0), _chunk(1)])
    assert await _chunks(pg_engine) == 2

    await _delete_chat(pg_engine)

    assert await _chunks(pg_engine) == 0


async def test_chunks_of_a_conversation_deleted_before_they_land_are_not_stored(
    pg_engine: AsyncEngine,
) -> None:
    await ensure_postgres_user(pg_engine, USER)

    await memory_vectors.upsert_conversation_chunks(USER, MODEL, [_chunk(0)])

    assert await _chunks(pg_engine) == 0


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
