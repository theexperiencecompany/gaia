"""The two-step memory search on real pgvector: ranked by the short vector, decided by the full one."""

from collections.abc import Sequence
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.memory import (
    HOSTED_EMBEDDING_MODEL,
    PASSAGE_VECTOR_DIMS,
    RESCORE_CANDIDATES_MIN,
)
from app.db.vector import memory_vectors
from shared.py.ids import new_object_id

MODEL = HOSTED_EMBEDDING_MODEL.name
DIMS = HOSTED_EMBEDDING_MODEL.dims
QUERY = [1.0] + [0.0] * (DIMS - 1)


def _vector(opening: float, tail: float = 0.0) -> list[float]:
    """Return a vector whose first dims point off the query by opening, and whose later ones by tail."""
    vector = [0.0] * DIMS
    vector[0], vector[1], vector[PASSAGE_VECTOR_DIMS] = 1.0, opening, tail
    return vector


@pytest.fixture
async def user(make_user: MakeUser) -> str:
    return await make_user(new_object_id())


async def _remember(
    engine: AsyncEngine, user: str, vectors: Sequence[list[float]], *, is_latest: bool = True
) -> list[uuid.UUID]:
    ids = [uuid.uuid4() for _ in vectors]
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO memories (id, user_id, kind, content, category_path, source_type,"
                " mentioned_at, version, is_latest, is_forgotten, importance)"
                " VALUES (:id, :user, 'fact', 'x', 'food', 'conversation', now(), 1, :latest, false, 0.5)"
            ),
            [{"id": each, "user": user, "latest": is_latest} for each in ids],
        )
    await memory_vectors.upsert_memories(user, MODEL, list(zip(ids, vectors, strict=True)))
    return ids


async def _found(user: str, n: int, *, min_similarity: float | None = None) -> list[uuid.UUID]:
    hits = await memory_vectors.nearest_memories(
        user, MODEL, QUERY, n, min_similarity=min_similarity
    )
    return [record.id for record, _ in hits]


async def _forget_short_vectors(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE memory_embeddings SET embedding_short = NULL"))


async def test_the_full_vector_decides_the_order_and_the_similarity(
    pg_engine: AsyncEngine, user: str
) -> None:
    """The short vector alone puts the first one on top; its later dims say otherwise."""
    misleading, best = await _remember(pg_engine, user, [_vector(0.0, tail=3.0), _vector(0.5)])

    hits = await memory_vectors.nearest_memories(user, MODEL, QUERY, 2)

    assert [record.id for record, _ in hits] == [best, misleading]
    assert [score for _, score in hits] == pytest.approx([1 / 1.25**0.5, 1 / 10**0.5])


async def test_enough_candidates_are_rescored_to_reach_past_misleading_ones(
    pg_engine: AsyncEngine, user: str
) -> None:
    misleading = [_vector(0.0, tail=3.0)] * (RESCORE_CANDIDATES_MIN - 1)
    ids = await _remember(pg_engine, user, [*misleading, _vector(0.5)])

    assert await _found(user, 1) == [ids[-1]]


async def test_a_wide_search_rescores_more_than_the_minimum(
    pg_engine: AsyncEngine, user: str
) -> None:
    ids = await _remember(
        pg_engine, user, [_vector(n / 100) for n in range(RESCORE_CANDIDATES_MIN + 10)]
    )

    assert await _found(user, len(ids)) == ids


async def test_a_search_sees_only_the_users_current_memories_above_the_floor(
    pg_engine: AsyncEngine, user: str, make_user: MakeUser
) -> None:
    near, _far = await _remember(pg_engine, user, [_vector(0.1), _vector(5.0)])
    await _remember(pg_engine, user, [_vector(0.0)], is_latest=False)
    await _remember(pg_engine, await make_user(new_object_id()), [_vector(0.0)])

    assert await _found(user, 10, min_similarity=0.5) == [near]


async def test_rows_without_a_short_vector_are_shortlisted_by_their_full_one(
    pg_engine: AsyncEngine, user: str
) -> None:
    """Between the migration and the release step's fill, and for rows the old release writes."""
    ids = await _remember(
        pg_engine, user, [*[_vector(5.0)] * RESCORE_CANDIDATES_MIN, _vector(0.5), _vector(0.1)]
    )
    await _forget_short_vectors(pg_engine)

    assert await _found(user, 2) == [ids[-1], ids[-2]]


async def test_the_fill_writes_what_an_upsert_would_and_then_finds_nothing(
    pg_engine: AsyncEngine, user: str
) -> None:
    await _remember(pg_engine, user, [_vector(n / 10, tail=1.0) for n in range(3)])
    stored = (
        "SELECT string_agg(embedding_short::text, ';' ORDER BY memory_id) FROM memory_embeddings"
    )
    async with pg_engine.connect() as connection:
        written_by_upsert = await connection.scalar(text(stored))
    await _forget_short_vectors(pg_engine)

    assert [await memory_vectors.fill_short_vectors(batch=2) for _ in range(3)] == [2, 1, 0]

    async with pg_engine.connect() as connection:
        assert await connection.scalar(text(stored)) == written_by_upsert


async def test_a_changed_embedding_is_shortlisted_by_its_new_short_vector(
    pg_engine: AsyncEngine, user: str
) -> None:
    ids = await _remember(pg_engine, user, [_vector(9.0), *[_vector(5.0)] * RESCORE_CANDIDATES_MIN])

    await memory_vectors.upsert_memories(user, MODEL, [(ids[0], _vector(0.1))])

    assert await _found(user, 1) == [ids[0]]
