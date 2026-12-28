"""Fill the pgvector rows of live memories and episode summaries that have none under the active model.

Postgres is the source: a row with no vector under the model is embedded and written, so the
release step and the hourly catch-up share one core. Idempotent; with nothing missing it writes
nothing.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import cast
import uuid

from sqlalchemy import String, exists, select
from sqlalchemy.sql import Select

from app.constants.log_tags import LogTag
from app.db.gaps import found_first
from app.db.tables.memory import (
    MemoryEmbedding,
    MemoryEpisode,
    MemoryEpisodeEmbedding,
    MemoryRecord,
)
from app.db.vector import memory_vectors
from app.embeddings.engine import active_model, embed_batch
from app.embeddings.fill import PAGE, Tally
from app.memory.pg_store._session import memory_session
from shared.py.wide_events import log

MEMORIES = "memories"
EPISODES = "episodes"


@dataclass(frozen=True)
class Item:
    """One vector to store: its key and the text behind it."""

    id: str
    user_id: str
    text: str
    day: date | None = None


Writer = Callable[[str, list[Item], list[list[float]]], Awaitable[None]]
PresentQuery = Callable[[str, list[str]], Select[tuple[str]]]


@dataclass(frozen=True)
class Source:
    """One kind of vector to fill: its items, how to tell what exists, how to write."""

    name: str
    pages: AsyncIterator[list[Item]]
    present_query: PresentQuery
    write: Writer


def memories_present(model: str, ids: list[str]) -> Select[tuple[str]]:
    """Select the memory ids among ids that already have a vector under model."""
    return select(MemoryEmbedding.memory_id.cast(String)).where(
        MemoryEmbedding.model == model, MemoryEmbedding.memory_id.in_([uuid.UUID(i) for i in ids])
    )


def episodes_present(model: str, ids: list[str]) -> Select[tuple[str]]:
    """Select the episode ids among ids that already have a vector under model."""
    return select(MemoryEpisodeEmbedding.episode_id.cast(String)).where(
        MemoryEpisodeEmbedding.model == model,
        MemoryEpisodeEmbedding.episode_id.in_([uuid.UUID(i) for i in ids]),
    )


async def present_ids(query: PresentQuery, model: str, ids: list[str]) -> set[str]:
    """Run a present query and return the ids it names."""
    async with memory_session() as session:
        return set((await session.execute(query(model, ids))).scalars())


async def _memory_pages(
    user_id: str | None, missing_under: str | None
) -> AsyncIterator[list[Item]]:
    after: uuid.UUID | None = None
    live = (MemoryRecord.is_latest.is_(True), MemoryRecord.is_forgotten.is_(False))
    while True:
        query = (
            select(MemoryRecord.id, MemoryRecord.user_id, MemoryRecord.content)
            .where(*live)
            .order_by(MemoryRecord.id)
            .limit(PAGE)
        )
        if user_id:
            query = query.where(MemoryRecord.user_id == user_id)
        if missing_under is not None:
            has_vector = exists().where(
                MemoryEmbedding.memory_id == MemoryRecord.id,
                MemoryEmbedding.model == missing_under,
            )
            gaps = found_first(select(MemoryRecord.id).where(*live, ~has_vector))
            query = query.where(MemoryRecord.id.in_(select(gaps.c.id)))
        if after is not None:
            query = query.where(MemoryRecord.id > after)
        async with memory_session() as session:
            rows = (await session.execute(query)).all()
        if not rows:
            return
        after = cast("uuid.UUID | None", rows[-1][0])
        yield [
            Item(id=str(memory_id), user_id=owner, text=content)
            for memory_id, owner, content in rows
        ]


async def _episode_pages(
    user_id: str | None, missing_under: str | None
) -> AsyncIterator[list[Item]]:
    after: uuid.UUID | None = None
    summarized = MemoryEpisode.summary.is_not(None)
    while True:
        query = (
            select(
                MemoryEpisode.id, MemoryEpisode.user_id, MemoryEpisode.date, MemoryEpisode.summary
            )
            .where(summarized)
            .order_by(MemoryEpisode.id)
            .limit(PAGE)
        )
        if user_id:
            query = query.where(MemoryEpisode.user_id == user_id)
        if missing_under is not None:
            has_vector = exists().where(
                MemoryEpisodeEmbedding.episode_id == MemoryEpisode.id,
                MemoryEpisodeEmbedding.model == missing_under,
            )
            gaps = found_first(select(MemoryEpisode.id).where(summarized, ~has_vector))
            query = query.where(MemoryEpisode.id.in_(select(gaps.c.id)))
        if after is not None:
            query = query.where(MemoryEpisode.id > after)
        async with memory_session() as session:
            rows = (await session.execute(query)).all()
        if not rows:
            return
        after = cast("uuid.UUID | None", rows[-1][0])
        yield [
            Item(id=str(episode_id), user_id=owner, text=summary or "", day=day)
            for episode_id, owner, day, summary in rows
        ]


def _memory_writer(model: str) -> Writer:
    async def write(owner: str, items: list[Item], vectors: list[list[float]]) -> None:
        await memory_vectors.upsert_memories(
            owner,
            model,
            [(uuid.UUID(item.id), vector) for item, vector in zip(items, vectors, strict=True)],
        )

    return write


def _episode_writer(model: str) -> Writer:
    async def write(owner: str, items: list[Item], vectors: list[list[float]]) -> None:
        for item, vector in zip(items, vectors, strict=True):
            if item.day is not None:
                await memory_vectors.upsert_episode(owner, item.day, model, vector)

    return write


def memory_source(model: str, user_id: str | None, *, only_missing: bool = False) -> Source:
    """Build the source of the live memories of user_id (everyone when None)."""
    pages = _memory_pages(user_id, model if only_missing else None)
    return Source(MEMORIES, pages, memories_present, _memory_writer(model))


def episode_source(model: str, user_id: str | None, *, only_missing: bool = False) -> Source:
    """Build the source of the episode summaries of user_id (everyone when None)."""
    pages = _episode_pages(user_id, model if only_missing else None)
    return Source(EPISODES, pages, episodes_present, _episode_writer(model))


async def fill_source(source: Source, *, model: str, dry_run: bool) -> Tally:
    """Walk one source and embed and write every item missing under model; dry_run only counts."""
    tally = Tally()
    async for items in source.pages:
        tally.seen += len(items)
        ids = [item.id for item in items]
        present = await present_ids(source.present_query, model, ids)
        missing = [item for item in items if item.id not in present and item.text]
        tally.present += len(items) - len(missing)
        if not missing:
            continue
        tally.embed += len(missing)
        tally.embed_chars += sum(len(item.text) for item in missing)
        if dry_run:
            continue
        vectors = await embed_batch([item.text for item in missing])
        embedded = dict(zip([item.id for item in missing], vectors, strict=True))
        by_user: dict[str, list[Item]] = {}
        for item in missing:
            by_user.setdefault(item.user_id, []).append(item)
        for owner, owned in by_user.items():
            await source.write(owner, owned, [embedded[item.id] for item in owned])
        tally.written += len(missing)
        log.info(f"{LogTag.VECTOR} fill progress", source=source.name, written=tally.written)
    return tally


async def fill_memory_vectors(
    *, apply: bool, user_id: str | None = None, only_missing: bool = False
) -> dict[str, Tally]:
    """Fill the missing memory and episode vectors of the active model; without apply only count.

    only_missing reads just the rows that lack a vector, so the tallies count those alone.
    """
    model = active_model().name
    sources = (
        memory_source(model, user_id, only_missing=only_missing),
        episode_source(model, user_id, only_missing=only_missing),
    )
    return {
        source.name: await fill_source(source, model=model, dry_run=not apply) for source in sources
    }
