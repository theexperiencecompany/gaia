"""What retain keeps when turns arrive one after another, twice, or at once, on real stores."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.constants.memory import (
    STATE_FACT_TTL_DAYS,
    MemoryShelfLife,
    MemorySourceType,
    ReconcileOutcome,
)
from app.db.tables.memory import MemoryConversationChunk, MemoryRecord
from app.memory.engine import memory_engine
from app.memory.extraction import MemoryExtractionError
from app.memory.pg_store._session import memory_session
from app.memory.schemas import ExtractedFact, ExtractedMemoryBatch, ReconcileBatchResult
from tests.helpers import ensure_postgres_conversation
from tests.integration.real.memory.llm import (
    FakeMemoryLLM,
    make_batch,
    make_fact,
    reconcile_against_first_candidate,
)
from tests.integration.real.memory.store import fetch_memory_rows

pytestmark = pytest.mark.memory

CHAT = "conv-write-path"


async def _say(
    user_id: str, *turns: tuple[str, str], new_from: int = 0, now: datetime | None = None
) -> None:
    await memory_engine.retain(
        user_id,
        [{"role": role, "content": content} for role, content in turns],
        source_type=MemorySourceType.CONVERSATION,
        conversation_id=CHAT,
        new_from=new_from,
        now=now,
    )


async def _transcript(user_id: str) -> set[str]:
    async with memory_session() as session:
        rows = await session.scalars(
            select(MemoryConversationChunk.content).where(
                MemoryConversationChunk.user_id == user_id
            )
        )
        return set(rows)


async def _live(user_id: str) -> list[MemoryRecord]:
    return [row for row in await fetch_memory_rows(user_id) if row.is_latest]


@pytest.mark.regression
async def test_every_turn_of_a_chat_stays_quotable_after_the_later_ones(
    memory_user: str, pg_engine: AsyncEngine, fake_llm: FakeMemoryLLM
) -> None:
    """Chunks were numbered from 0 on every turn, so each turn overwrote the one before."""
    await ensure_postgres_conversation(pg_engine, CHAT, memory_user)
    fake_llm.respond(ExtractedMemoryBatch, make_batch())
    first = [("user", "Which Lisbon hotel?"), ("gaia", "Casa Balthazar, by the castle.")]
    second = [("user", "And for dinner?"), ("gaia", "Book Prado for eight.")]

    await _say(memory_user, *first)
    await _say(memory_user, *first, *second, new_from=len(first))
    await _say(memory_user, *first, *second)

    assert await _transcript(memory_user) == {
        "user: Which Lisbon hotel?\ngaia: Casa Balthazar, by the castle.",
        "user: And for dinner?\ngaia: Book Prado for eight.",
    }
    hits = await memory_engine.recall_transcripts(memory_user, "what hotel did you suggest", 1)
    assert "Casa Balthazar" in hits[0][1]


@pytest.mark.regression
async def test_a_failed_extraction_raises_so_the_turn_is_learned_from_later(
    memory_user: str, fake_llm: FakeMemoryLLM
) -> None:
    fake_llm.respond(ExtractedMemoryBatch, None)

    with pytest.raises(MemoryExtractionError):
        await memory_engine.retain(
            memory_user,
            [{"role": "user", "content": "I moved to Goa"}],
            source_type=MemorySourceType.CONVERSATION,
        )


@pytest.mark.regression
async def test_two_saves_of_the_same_fact_at_once_keep_one(
    memory_user: str, real_redis: Redis, fake_llm: FakeMemoryLLM
) -> None:
    """Each looked for the fact before the other had stored it, so both stored it."""
    fake_llm.respond(ExtractedMemoryBatch, make_batch([make_fact("Arjun is vegetarian.")]))

    await asyncio.gather(
        *(
            memory_engine.retain(
                memory_user,
                [{"role": "user", "content": "I'm vegetarian"}],
                source_type=MemorySourceType.CONVERSATION,
            )
            for _ in range(4)
        )
    )

    assert [row.content for row in await _live(memory_user)] == ["Arjun is vegetarian."]


@pytest.mark.regression
@pytest.mark.parametrize(
    ("first", "again", "kept_as", "days_kept"),
    [
        (MemoryShelfLife.STATE, MemoryShelfLife.STATE, MemoryShelfLife.STATE, STATE_FACT_TTL_DAYS),
        (MemoryShelfLife.STATE, MemoryShelfLife.DURABLE, MemoryShelfLife.DURABLE, None),
        (MemoryShelfLife.DURABLE, MemoryShelfLife.STATE, MemoryShelfLife.DURABLE, None),
    ],
)
async def test_saying_a_fact_again_keeps_it_for_as_long_as_the_longer_of_the_two(
    memory_user: str,
    fake_llm: FakeMemoryLLM,
    first: MemoryShelfLife,
    again: MemoryShelfLife,
    kept_as: MemoryShelfLife,
    days_kept: int | None,
) -> None:
    """A repeated fact still expired 60 days after the first time it was said."""
    later = datetime.now(UTC).replace(microsecond=0)
    earlier = later - timedelta(days=50)

    def said(shelf_life: MemoryShelfLife) -> ExtractedFact:
        return make_fact("Arjun has 12 clients.", shelf_life=shelf_life)

    for shelf_life, now in ((first, earlier), (again, later)):
        fake_llm.respond(ExtractedMemoryBatch, make_batch([said(shelf_life)]))
        await memory_engine.retain(
            memory_user,
            [{"role": "user", "content": "I have 12 clients"}],
            source_type=MemorySourceType.CONVERSATION,
            now=now,
        )

    (row,) = await _live(memory_user)
    assert row.shelf_life == kept_as.value
    assert row.forget_after == (None if days_kept is None else later + timedelta(days=days_kept))


@pytest.mark.regression
async def test_replaying_an_old_chat_does_not_undo_what_was_said_since(
    memory_user: str, fake_llm: FakeMemoryLLM
) -> None:
    now = datetime.now(UTC)
    fake_llm.respond(
        ReconcileBatchResult, reconcile_against_first_candidate(ReconcileOutcome.UPDATES)
    )
    for content, said_at in (
        ("Arjun lives in Goa.", now),
        ("Arjun lives in Pune.", now - timedelta(days=90)),
    ):
        fake_llm.respond(ExtractedMemoryBatch, make_batch([make_fact(content, category="life")]))
        await memory_engine.retain(
            memory_user,
            [{"role": "user", "content": content}],
            source_type=MemorySourceType.CONVERSATION,
            now=said_at,
        )

    assert [row.content for row in await _live(memory_user)] == ["Arjun lives in Goa."]
