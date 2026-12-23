"""The comms fast lane against real Postgres and Redis: semantic hits, pins and shared words."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest

from app.config.settings import settings
from app.constants.memory import HOSTED_EMBEDDING_MODEL, MEMORY_VECTOR_MODEL
from app.db.vector import memory_vectors
from app.embeddings import hosted
from app.memory import fast_recall, vector_index
from app.memory.pg_store.memories import mark_forgotten
from tests.integration.real.memory.store import seed_memories


def _direction(*leading: float) -> list[float]:
    """Build a hand-made vector of the hosted model size: the given leading values, then zeros."""
    return [*leading, *[0.0] * (HOSTED_EMBEDDING_MODEL.dims - len(leading))]


# Hand-made unit directions stand in for a model: these tests prove the lane's
# plumbing (held vectors, versioning, liveness, ordering), not a model's quality.
GIRLFRIEND, DOG, MOTHER = _direction(1.0), _direction(0.0, 1.0), _direction(0.0, 0.0, 1.0)
CELLO = _direction(0.0, 0.0, 0.0, 1.0)
NEAR_GIRLFRIEND = _direction(0.95, 0.05)
# Far past any stall a loaded CI worker shows (16s seen), and still a bound on a hung step.
_NO_DEADLINE_SECONDS = 60.0


@contextmanager
def query_embeds_to(vector: Sequence[float]) -> Generator[None]:
    """Report OpenAI configured, make the query embedding return vector, and lift the semantic deadline.

    The deadline is the unit tests' subject; on a shared runner it cut off these plumbing checks.
    """
    hosted_deployment = replace(settings.deployment, hosted_embeddings=True)
    with (
        patch.object(type(settings), "deployment", new=property(lambda _self: hosted_deployment)),
        patch.object(hosted, "configured", return_value=True),
        patch.object(hosted, "embed_query", new=AsyncMock(return_value=list(vector))),
        patch.object(fast_recall, "FAST_RECALL_SEMANTIC_BUDGET_SECONDS", _NO_DEADLINE_SECONDS),
    ):
        yield


pytestmark = pytest.mark.memory

#: These judge what the semantic step finds; a shared CI runner can miss the
#: 0.19s production deadline. The deadline is unit-tested in tests/unit/memory.
_PATIENT_SEMANTIC_BUDGET_SECONDS = 30.0


@pytest.fixture(autouse=True)
def patient_semantic_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the lane's semantic step a budget no shared runner can miss."""
    monkeypatch.setattr(
        fast_recall, "FAST_RECALL_SEMANTIC_BUDGET_SECONDS", _PATIENT_SEMANTIC_BUDGET_SECONDS
    )


async def test_a_single_shared_word_is_enough_to_match(memory_user: str) -> None:
    """websearch_to_tsquery ANDs every term, so a conversational turn matched nothing."""
    await seed_memories(
        memory_user,
        [
            {"content": "Flies Lufthansa and always books a window seat."},
            {"content": "Allergic to peanuts."},
        ],
    )

    entries = await fast_recall.fast_recall(
        memory_user, "hey which seat should I pick for tomorrow's flight", conversation_id=None
    )

    assert [e.content for e in entries] == ["Flies Lufthansa and always books a window seat."]


async def test_pinned_memories_come_first_even_with_no_shared_words(memory_user: str) -> None:
    pinned, other = await seed_memories(
        memory_user,
        [
            {"content": "Partner's name is Priya."},
            {"content": "Prefers morning meetings."},
        ],
    )
    await fast_recall.store_precomputed(memory_user, "conv-1", [str(pinned.id)])

    entries = await fast_recall.fast_recall(memory_user, "morning plans", conversation_id="conv-1")

    assert [e.content for e in entries] == [pinned.content, other.content]


async def test_a_forgotten_pinned_memory_never_renders(memory_user: str) -> None:
    (pinned,) = await seed_memories(memory_user, [{"content": "Lives in Berlin."}])
    await fast_recall.store_precomputed(memory_user, "conv-1", [str(pinned.id)])
    await mark_forgotten(str(pinned.id), memory_user, "user asked to forget")

    entries = await fast_recall.fast_recall(
        memory_user, "where do I live", conversation_id="conv-1"
    )

    assert entries == []


async def test_nothing_to_match_returns_nothing(memory_user: str) -> None:
    await seed_memories(memory_user, [{"content": "Allergic to peanuts."}])

    assert await fast_recall.fast_recall(memory_user, "?!", conversation_id=None) == []


async def _seed_with_vectors(user_id: str) -> tuple[str, str, str]:
    girlfriend, dog, mother = await seed_memories(
        user_id,
        [
            {"content": "Girlfriend is Priya; they met in college in Pune."},
            {"content": "Dog's name is Max, a golden retriever."},
            {"content": "Mother's name is Sunita."},
        ],
    )
    await memory_vectors.upsert_memories(
        user_id,
        MEMORY_VECTOR_MODEL,
        [(girlfriend.id, GIRLFRIEND), (dog.id, DOG), (mother.id, MOTHER)],
    )
    return girlfriend.content, dog.content, mother.content


async def test_a_semantic_hit_needs_no_shared_word(memory_user: str) -> None:
    girlfriend, _dog, _mother = await _seed_with_vectors(memory_user)
    with query_embeds_to(NEAR_GIRLFRIEND):
        entries = await fast_recall.fast_recall(
            memory_user, "who am I dating", conversation_id=None
        )

    assert entries[0].content == girlfriend


async def test_a_semantic_hit_outranks_word_matches_that_mislead(memory_user: str) -> None:
    """The word name matches the dog and the mother; the semantic hit still comes first."""
    girlfriend, dog, mother = await _seed_with_vectors(memory_user)
    with query_embeds_to(NEAR_GIRLFRIEND):
        entries = await fast_recall.fast_recall(
            memory_user, "what's my gf's name", conversation_id=None
        )

    assert entries[0].content == girlfriend
    assert {e.content for e in entries[1:]} >= {dog, mother}


async def test_a_memory_written_after_a_search_is_found_next_turn(
    memory_user: str,
) -> None:
    await _seed_with_vectors(memory_user)
    with query_embeds_to(CELLO):
        assert await fast_recall.fast_recall(memory_user, "zzz", conversation_id=None) == []

    (late,) = await seed_memories(memory_user, [{"content": "Plays the cello on Sundays."}])
    with (
        patch.object(hosted, "configured", return_value=True),
        patch.object(hosted, "embed_documents", new=AsyncMock(return_value=[CELLO])),
    ):
        await vector_index.index_memories(memory_user, [(late.id, late.content)])

    with query_embeds_to(CELLO):
        entries = await fast_recall.fast_recall(memory_user, "zzz", conversation_id=None)

    assert [e.content for e in entries] == [late.content]


async def test_a_forgotten_memory_with_a_stored_vector_never_renders(memory_user: str) -> None:
    await _seed_with_vectors(memory_user)
    with query_embeds_to(NEAR_GIRLFRIEND):
        before = await fast_recall.fast_recall(memory_user, "zzz", conversation_id=None)
    await mark_forgotten(str(before[0].id), memory_user, "user asked to forget")

    with query_embeds_to(NEAR_GIRLFRIEND):
        after = await fast_recall.fast_recall(memory_user, "zzz", conversation_id=None)

    assert before[0].content not in [e.content for e in after]
