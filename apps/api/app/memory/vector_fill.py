"""Fill the pgvector rows of live memories and episode summaries that have none under the active model.

Postgres is the source: a row with no vector under the model is embedded and written, so the
release step and the hourly catch-up share one core. Idempotent; with nothing missing it writes
nothing. Sources the legacy stores alone hold (conversation chunks, memory_vectors) are the
migration script's.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import date
import uuid

from sqlalchemy import String, select
from sqlalchemy.sql import Select

from app.constants.log_tags import LogTag
from app.embeddings.engine import active_model, embed_batch
from app.embeddings.fill import PAGE, Tally
from app.memory import vector_store
from app.memory.pg_store._session import memory_session
from app.models.memory_db_models import (
    MemoryEmbedding,
    MemoryEpisode,
    MemoryEpisodeEmbedding,
    MemoryRecord,
)
from shared.py.wide_events import log

MEMORIES = "memories"
EPISODES = "episodes"


@dataclass(frozen=True)
class Item:
    """One vector to store: its key, the text behind it, and a vector when one can be reused."""

    id: str
    user_id: str
    text: str
    vector: list[float] | None = None
    day: date | None = None
    source_id: str = ""


Writer = Callable[[str, list[Item], list[list[float]]], Awaitable[None]]
PresentQuery = Callable[[str, list[str]], Select[tuple[str]]]


@dataclass(frozen=True)
class Source:
    """One kind of vector to fill: its items, how to tell what exists, how to write.

    legacy_vectors returns vectors a legacy store already holds for ids (skipping their embed);
    legacy_present names ids a legacy store counts as already filled.
    """

    name: str
    pages: AsyncIterator[list[Item]]
    present_query: PresentQuery
    write: Writer
    legacy_vectors: Callable[[list[str]], Awaitable[dict[str, list[float]]]] | None = None
    legacy_present: Callable[[str, list[str]], Awaitable[set[str]]] | None = None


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


async def _memory_pages(user_id: str | None) -> AsyncIterator[list[Item]]:
    after: uuid.UUID | None = None
    while True:
        query = (
            select(MemoryRecord.id, MemoryRecord.user_id, MemoryRecord.content)
            .where(MemoryRecord.is_latest.is_(True), MemoryRecord.is_forgotten.is_(False))
            .order_by(MemoryRecord.id)
            .limit(PAGE)
        )
        if user_id:
            query = query.where(MemoryRecord.user_id == user_id)
        if after is not None:
            query = query.where(MemoryRecord.id > after)
        async with memory_session() as session:
            rows = (await session.execute(query)).all()
        if not rows:
            return
        after = rows[-1][0]
        yield [
            Item(id=str(memory_id), user_id=owner, text=content)
            for memory_id, owner, content in rows
        ]


async def _episode_pages(user_id: str | None) -> AsyncIterator[list[Item]]:
    after: uuid.UUID | None = None
    while True:
        query = (
            select(
                MemoryEpisode.id, MemoryEpisode.user_id, MemoryEpisode.date, MemoryEpisode.summary
            )
            .where(MemoryEpisode.summary.is_not(None))
            .order_by(MemoryEpisode.id)
            .limit(PAGE)
        )
        if user_id:
            query = query.where(MemoryEpisode.user_id == user_id)
        if after is not None:
            query = query.where(MemoryEpisode.id > after)
        async with memory_session() as session:
            rows = (await session.execute(query)).all()
        if not rows:
            return
        after = rows[-1][0]
        yield [
            Item(id=str(episode_id), user_id=owner, text=summary or "", day=day)
            for episode_id, owner, day, summary in rows
        ]


def _memory_writer(model: str) -> Writer:
    async def write(owner: str, items: list[Item], vectors: list[list[float]]) -> None:
        await vector_store.upsert_memories(
            owner,
            model,
            [(uuid.UUID(item.id), vector) for item, vector in zip(items, vectors, strict=True)],
        )

    return write


def _episode_writer(model: str) -> Writer:
    async def write(owner: str, items: list[Item], vectors: list[list[float]]) -> None:
        for item, vector in zip(items, vectors, strict=True):
            if item.day is not None:
                await vector_store.upsert_episode(owner, item.day, model, vector)

    return write


def memory_source(model: str, user_id: str | None) -> Source:
    """Build the source of the live memories of user_id (everyone when None)."""
    return Source(MEMORIES, _memory_pages(user_id), memories_present, _memory_writer(model))


def episode_source(model: str, user_id: str | None) -> Source:
    """Build the source of the episode summaries of user_id (everyone when None)."""
    return Source(EPISODES, _episode_pages(user_id), episodes_present, _episode_writer(model))


async def fill_source(source: Source, *, model: str, dry_run: bool) -> Tally:
    """Walk one source and embed and write every item missing under model; dry_run only counts."""
    tally = Tally()
    async for items in source.pages:
        tally.seen += len(items)
        ids = [item.id for item in items]
        present = await present_ids(source.present_query, model, ids)
        if source.legacy_present is not None:
            present |= await source.legacy_present(model, ids)
        missing = [item for item in items if item.id not in present and item.text]
        tally.present += len(items) - len(missing)
        if not missing:
            continue
        reusable = {item.id: item.vector for item in missing if item.vector is not None}
        if source.legacy_vectors is not None:
            reusable |= await source.legacy_vectors(
                [item.id for item in missing if item.id not in reusable]
            )
        to_embed = [item for item in missing if item.id not in reusable]
        tally.copy += len(missing) - len(to_embed)
        tally.embed += len(to_embed)
        tally.embed_chars += sum(len(item.text) for item in to_embed)
        if dry_run:
            continue
        vectors = await embed_batch([item.text for item in to_embed])
        embedded = dict(zip([item.id for item in to_embed], vectors, strict=True))
        by_user: dict[str, list[Item]] = {}
        for item in missing:
            by_user.setdefault(item.user_id, []).append(item)
        for owner, owned in by_user.items():
            await source.write(
                owner, owned, [reusable.get(item.id) or embedded[item.id] for item in owned]
            )
        tally.written += len(missing)
        log.info(f"{LogTag.VECTOR} fill progress", source=source.name, written=tally.written)
    return tally


async def fill_memory_vectors(*, apply: bool, user_id: str | None = None) -> dict[str, Tally]:
    """Fill the missing memory and episode vectors of the active model; without apply only count."""
    model = active_model().name
    return {
        source.name: await fill_source(source, model=model, dry_run=not apply)
        for source in (memory_source(model, user_id), episode_source(model, user_id))
    }
