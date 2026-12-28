"""The memory engine's vectors in Postgres (pgvector): facts, day summaries and conversation chunks.

Every row is keyed by the model that embedded it, so the fast lane's hosted
vectors and self-host's local ones live side by side. Search is an exact cosine
scan of one user's rows (a user holds thousands at most), so nothing an index
approximates is ever missed. Whether a memory is live is read from memories at
query time; nothing here is copied from it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
import uuid

from sqlalchemy import (
    ColumnElement,
    Select,
    delete,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.memory import HNSW_EF_SEARCH, HNSW_ITERATIVE_SCAN
from app.db.memory_scope import EVERYTHING, RecallScope, TimeWindow
from app.db.pgvector import cosine_distance, cosine_similarity, model_vector
from app.db.tables.memory import (
    MemoryEmbedding,
    MemoryEpisode,
    MemoryEpisodeEmbedding,
    MemoryRecord,
)
from app.memory.pg_store._session import memory_session


@dataclass(frozen=True)
class EpisodeHit:
    """A day's summary and its similarity to the query."""

    date: date
    summary: str
    similarity: float


def _not_expired() -> ColumnElement[bool]:
    return MemoryRecord.forget_after.is_(None) | (MemoryRecord.forget_after > datetime.now(UTC))


async def upsert_memories(
    user_id: str, model: str, vectors: Sequence[tuple[uuid.UUID, Sequence[float]]]
) -> None:
    """Store (memory_id, embedding) pairs under model, replacing any earlier embedding."""
    if not vectors:
        return
    statement = pg_insert(MemoryEmbedding).values(
        [
            {"memory_id": memory_id, "model": model, "user_id": user_id, "embedding": list(vector)}
            for memory_id, vector in vectors
        ]
    )
    async with memory_session() as session:
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[MemoryEmbedding.memory_id, MemoryEmbedding.model],
                set_={"embedding": statement.excluded.embedding},
            )
        )
        await session.commit()


def _nearest(
    user_id: str, model: str, distance: ColumnElement[float], n: int
) -> Select[tuple[MemoryRecord, float]]:
    return (
        select(MemoryRecord, (1 - distance).label("similarity"))
        .join(MemoryEmbedding)
        .where(
            MemoryEmbedding.user_id == user_id,
            MemoryEmbedding.model == model,
            MemoryRecord.is_latest.is_(True),
            MemoryRecord.is_forgotten.is_(False),
            _not_expired(),
        )
        .order_by(distance)
        .limit(n)
    )


async def _tune_search(session: AsyncSession) -> None:
    await session.execute(
        select(
            func.set_config("hnsw.ef_search", str(HNSW_EF_SEARCH), True),
            func.set_config("hnsw.iterative_scan", HNSW_ITERATIVE_SCAN, True),
        )
    )


async def _best_first(
    session: AsyncSession, search: Select[tuple[MemoryRecord, float]]
) -> list[tuple[MemoryRecord, float]]:
    """Run a search; relaxed_order may return near-ties out of order, so they are sorted again."""
    hits = [(record, float(score)) for record, score in (await session.execute(search)).all()]
    return sorted(hits, key=lambda hit: hit[1], reverse=True)


async def nearest_memories(
    user_id: str,
    model: str,
    query: Sequence[float],
    n: int,
    *,
    min_similarity: float | None = None,
    scope: RecallScope = EVERYTHING,
) -> list[tuple[MemoryRecord, float]]:
    """Return up to n (memory, cosine similarity) of the user's current memories, best first.

    Forgotten, expired and superseded memories never match; min_similarity drops weaker
    matches and scope those outside it.
    """
    distance = cosine_distance(model_vector(MemoryEmbedding.embedding, model), query)
    search = _nearest(user_id, model, distance, n).where(*scope.filters())
    if min_similarity is not None:
        search = search.where(distance <= 1 - min_similarity)
    async with memory_session() as session:
        await _tune_search(session)
        return await _best_first(session, search)


async def nearest_to_each(
    user_id: str, model: str, queries: Sequence[Sequence[float]], n: int
) -> list[list[tuple[MemoryRecord, float]]]:
    """Return what nearest_memories would for each query, on one connection."""
    vectors = model_vector(MemoryEmbedding.embedding, model)
    searches = [_nearest(user_id, model, cosine_distance(vectors, query), n) for query in queries]
    async with memory_session() as session:
        await _tune_search(session)
        return [await _best_first(session, search) for search in searches]


async def upsert_episode(
    user_id: str, episode_date: date, model: str, embedding: Sequence[float]
) -> None:
    """Store the embedding of a day's summary; a no-op when the day has no journal page."""
    async with memory_session() as session:
        episode_id = (
            await session.execute(
                select(MemoryEpisode.id).where(
                    MemoryEpisode.user_id == user_id, MemoryEpisode.date == episode_date
                )
            )
        ).scalar_one_or_none()
        if episode_id is None:
            return
        statement = pg_insert(MemoryEpisodeEmbedding).values(
            episode_id=episode_id, model=model, user_id=user_id, embedding=list(embedding)
        )
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[MemoryEpisodeEmbedding.episode_id, MemoryEpisodeEmbedding.model],
                set_={"embedding": statement.excluded.embedding},
            )
        )
        await session.commit()


async def nearest_episodes(
    user_id: str,
    model: str,
    query: Sequence[float],
    n: int,
    *,
    window: TimeWindow = TimeWindow(),
) -> list[EpisodeHit]:
    """Return up to n of the user's summarized days most similar to the query, best first."""
    similarity = cosine_similarity(model_vector(MemoryEpisodeEmbedding.embedding, model), query)
    statement = (
        select(MemoryEpisode.date, MemoryEpisode.summary, similarity)
        .join(MemoryEpisode)
        .where(
            MemoryEpisodeEmbedding.user_id == user_id,
            MemoryEpisodeEmbedding.model == model,
            MemoryEpisode.summary.is_not(None),
            *window.covers_day(MemoryEpisode.date),
        )
        .order_by(similarity.desc())
        .limit(n)
    )
    async with memory_session() as session:
        rows = (await session.execute(statement)).all()
    return [
        EpisodeHit(date=day, summary=summary or "", similarity=float(score))
        for day, summary, score in rows
    ]


async def delete_user(user_id: str) -> None:
    """Hard-delete the vector of every memory and day the user has, under every model."""
    async with memory_session() as session:
        for table in (MemoryEmbedding, MemoryEpisodeEmbedding):
            await session.execute(delete(table).where(table.user_id == user_id))
        await session.commit()
