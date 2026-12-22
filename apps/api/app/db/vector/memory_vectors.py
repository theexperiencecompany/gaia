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
    delete,
    exists,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.memory import HNSW_EF_SEARCH, HNSW_ITERATIVE_SCAN
from app.db.live_parents import live_parents
from app.db.pgvector import cosine_distance, cosine_similarity, model_vector
from app.db.tables.conversations import ConversationRow
from app.db.tables.memory import (
    MemoryConversationChunk,
    MemoryEmbedding,
    MemoryEpisode,
    MemoryEpisodeEmbedding,
    MemoryRecord,
)
from app.memory.pg_store._session import memory_session


@dataclass(frozen=True)
class ConversationChunk:
    """A verbatim window of one conversation, ready to store."""

    id: str
    conversation_id: str
    date: date
    content: str
    embedding: Sequence[float]


@dataclass(frozen=True)
class ChunkHit:
    """A stored conversation chunk and its similarity to the query."""

    date: date
    content: str
    similarity: float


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


async def nearest_memories(
    user_id: str,
    model: str,
    query: Sequence[float],
    n: int,
    *,
    min_similarity: float | None = None,
) -> list[tuple[str, float]]:
    """Return up to n (memory_id, cosine similarity) of the user's current memories, best first.

    Forgotten, expired and superseded memories never match; min_similarity drops weaker matches.
    """
    distance = cosine_distance(model_vector(MemoryEmbedding.embedding, model), query)
    statement = (
        select(MemoryEmbedding.memory_id, (1 - distance).label("similarity"))
        .join(MemoryRecord)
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
    if min_similarity is not None:
        statement = statement.where(distance <= 1 - min_similarity)
    async with memory_session() as session:
        await session.execute(
            select(
                func.set_config("hnsw.ef_search", str(HNSW_EF_SEARCH), True),
                func.set_config("hnsw.iterative_scan", HNSW_ITERATIVE_SCAN, True),
            )
        )
        rows = (await session.execute(statement)).all()
    # relaxed_order may return near-ties out of order; the caller gets best first.
    hits = [(str(memory_id), float(score)) for memory_id, score in rows]
    return sorted(hits, key=lambda hit: hit[1], reverse=True)


async def has_memories(user_id: str, model: str) -> bool:
    """Whether the user has any live memory embedded under model."""
    statement = select(
        exists().where(
            MemoryEmbedding.user_id == user_id,
            MemoryEmbedding.model == model,
            MemoryRecord.id == MemoryEmbedding.memory_id,
            MemoryRecord.is_latest.is_(True),
            MemoryRecord.is_forgotten.is_(False),
            _not_expired(),
        )
    )
    async with memory_session() as session:
        return bool((await session.execute(statement)).scalar())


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
    user_id: str, model: str, query: Sequence[float], n: int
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


async def upsert_conversation_chunks(
    user_id: str, model: str, chunks: Sequence[ConversationChunk]
) -> None:
    """Store conversation chunks under model, replacing any earlier copy of the same chunk.

    A chunk of a conversation the user deleted while it was being embedded is not stored.
    """
    if not chunks:
        return
    async with memory_session() as session:
        live = set(
            await session.scalars(
                live_parents(
                    ConversationRow.conversation_id,
                    ConversationRow.user_id,
                    user_id,
                    {chunk.conversation_id for chunk in chunks},
                )
            )
        )
        kept = [chunk for chunk in chunks if chunk.conversation_id in live]
        if kept:
            statement = pg_insert(MemoryConversationChunk).values(
                [
                    {
                        "id": chunk.id,
                        "model": model,
                        "user_id": user_id,
                        "conversation_id": chunk.conversation_id,
                        "date": chunk.date,
                        "content": chunk.content,
                        "embedding": list(chunk.embedding),
                    }
                    for chunk in kept
                ]
            )
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[MemoryConversationChunk.id, MemoryConversationChunk.model],
                    set_={
                        "content": statement.excluded.content,
                        "embedding": statement.excluded.embedding,
                    },
                )
            )
        await session.commit()


async def nearest_conversation_chunks(
    user_id: str, model: str, query: Sequence[float], n: int
) -> list[ChunkHit]:
    """Return up to n of the user's conversation chunks most similar to the query, best first."""
    similarity = cosine_similarity(model_vector(MemoryConversationChunk.embedding, model), query)
    statement = (
        select(MemoryConversationChunk.date, MemoryConversationChunk.content, similarity)
        .where(MemoryConversationChunk.user_id == user_id, MemoryConversationChunk.model == model)
        .order_by(similarity.desc())
        .limit(n)
    )
    async with memory_session() as session:
        rows = (await session.execute(statement)).all()
    return [
        ChunkHit(date=day, content=content, similarity=float(score)) for day, content, score in rows
    ]


async def delete_conversation_chunks(user_id: str, conversation_id: str) -> None:
    """Hard-delete the verbatim chunks of one conversation under every model."""
    async with memory_session() as session:
        await session.execute(
            delete(MemoryConversationChunk).where(
                MemoryConversationChunk.user_id == user_id,
                MemoryConversationChunk.conversation_id == conversation_id,
            )
        )
        await session.commit()


async def delete_user(user_id: str) -> None:
    """Hard-delete every vector the user has, under every model."""
    async with memory_session() as session:
        for table in (MemoryEmbedding, MemoryEpisodeEmbedding, MemoryConversationChunk):
            await session.execute(delete(table).where(table.user_id == user_id))
        await session.commit()
