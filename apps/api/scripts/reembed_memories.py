"""Move memory vectors into pgvector under the active embedding model; resumable, never touches a source.

Sources, in order, each written under (id, model) and skipped where already present:

1. memory_vectors (the fast lane's packed float32 rows): copied as they are, for their own model.
2. Live memories: the legacy Chroma vector when it was made by the target model, else embedded.
3. Episode summaries (Postgres): embedded (legacy episode ids are not episode rows).
4. Conversation chunks: only in legacy Chroma; copied when made by the target model, else embedded.

    uv run python -m scripts.reembed_memories --dry-run      # counts, tokens, cost; writes nothing
    uv run python -m scripts.reembed_memories                # fill
    uv run python -m scripts.reembed_memories --drop-legacy  # once nothing is missing: drop the legacy stores
"""

import argparse
import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import sys
from typing import Final
import uuid

sys.path.insert(0, str(Path(__file__).parent.parent))

from chromadb.api.models.AsyncCollection import AsyncCollection
from chromadb.errors import NotFoundError
import numpy as np
from sqlalchemy import String, select, text
from sqlalchemy.sql import Select

from app.constants.chroma import CHROMA_COLLECTION_SUFFIX
from app.constants.memory import (
    HOSTED_EMBEDDING_MODEL,
    LEGACY_CHROMA_CONVERSATION_CHUNKS_COLLECTION,
    LEGACY_CHROMA_MEMORIES_COLLECTION,
    LEGACY_CHROMA_MEMORY_EPISODES_COLLECTION,
    LOCAL_EMBEDDING_MODEL,
)
from app.core.provider_registration import boot_process
from app.db.chroma.chromadb import ChromaClient
from app.embeddings.engine import active_model, embed_batch
from app.memory import vector_store
from app.memory.pg_store._session import memory_session
from app.memory.vector_store import ConversationChunk
from app.models.memory_db_models import (
    MemoryConversationChunk,
    MemoryEmbedding,
    MemoryEpisode,
    MemoryEpisodeEmbedding,
    MemoryRecord,
)

PAGE: Final = 256
# OpenAI bills tokens; English text averages ~4 characters a token.
CHARS_PER_TOKEN: Final = 4
USD_PER_MILLION_TOKENS: Final = {HOSTED_EMBEDDING_MODEL.name: 0.02}
#: Every legacy Chroma memory vector was made by the local model.
LEGACY_CHROMA_MODEL: Final = LOCAL_EMBEDDING_MODEL.name
LEGACY_TABLE: Final = "memory_vectors"
LEGACY_CHROMA_COLLECTIONS: Final = (
    LEGACY_CHROMA_MEMORIES_COLLECTION,
    LEGACY_CHROMA_MEMORY_EPISODES_COLLECTION,
    LEGACY_CHROMA_CONVERSATION_CHUNKS_COLLECTION,
)


@dataclass(frozen=True)
class Item:
    """One vector to store: its key, the text behind it, and a vector when one can be reused."""

    id: str
    user_id: str
    text: str
    vector: list[float] | None = None
    day: date | None = None
    source_id: str = ""


@dataclass
class Tally:
    """What one source needs and what a run did."""

    seen: int = 0
    present: int = 0
    copy: int = 0
    embed: int = 0
    embed_chars: int = 0
    written: int = 0


Writer = Callable[[str, list[Item], list[list[float]]], Awaitable[None]]
PresentQuery = Callable[[str, list[str]], Select[tuple[str]]]


@dataclass(frozen=True)
class Source:
    """One kind of vector to fill: where its items come from, how to tell what exists, how to write."""

    name: str
    pages: AsyncIterator[list[Item]]
    present_query: PresentQuery
    write: Writer
    reuse_from: AsyncCollection | None = None
    reuse_carried: bool = False
    count_packed: bool = False


def _legacy_name(base: str) -> str:
    return base + CHROMA_COLLECTION_SUFFIX


async def _legacy_collection(base: str) -> AsyncCollection | None:
    client = await ChromaClient.get_client()
    try:
        return await client.get_collection(name=_legacy_name(base))
    except NotFoundError:
        return None


async def _legacy_vectors(
    collection: AsyncCollection | None, ids: list[str]
) -> dict[str, list[float]]:
    if collection is None or not ids:
        return {}
    found = await collection.get(ids=ids, include=["embeddings"])
    embeddings = found["embeddings"] if found["embeddings"] is not None else []
    return {
        vector_id: [float(x) for x in vector]
        for vector_id, vector in zip(found["ids"], embeddings, strict=True)
    }


async def _legacy_table_exists() -> bool:
    async with memory_session() as session:
        result = await session.execute(
            text("SELECT to_regclass(:t) IS NOT NULL"), {"t": LEGACY_TABLE}
        )
        return bool(result.scalar())


def _memories_present(model: str, ids: list[str]) -> Select[tuple[str]]:
    return select(MemoryEmbedding.memory_id.cast(String)).where(
        MemoryEmbedding.model == model, MemoryEmbedding.memory_id.in_([uuid.UUID(i) for i in ids])
    )


def _episodes_present(model: str, ids: list[str]) -> Select[tuple[str]]:
    return select(MemoryEpisodeEmbedding.episode_id.cast(String)).where(
        MemoryEpisodeEmbedding.model == model,
        MemoryEpisodeEmbedding.episode_id.in_([uuid.UUID(i) for i in ids]),
    )


def _chunks_present(model: str, ids: list[str]) -> Select[tuple[str]]:
    return select(MemoryConversationChunk.id).where(
        MemoryConversationChunk.model == model, MemoryConversationChunk.id.in_(ids)
    )


async def _present(query: PresentQuery, model: str, ids: list[str]) -> set[str]:
    async with memory_session() as session:
        return set((await session.execute(query(model, ids))).scalars())


async def _packed_present(model: str, ids: list[str]) -> set[str]:
    """Memory ids step 1 copies (or copied) from memory_vectors under model."""
    if not await _legacy_table_exists():
        return set()
    async with memory_session() as session:
        rows = await session.execute(
            text(
                f"SELECT memory_id::text FROM {LEGACY_TABLE} "  # noqa: S608 -- constant table name
                "WHERE model = :model AND memory_id::text = ANY(:ids)"
            ),
            {"model": model, "ids": ids},
        )
        return {row[0] for row in rows}


async def _packed_pages(
    user_id: str | None,
) -> AsyncIterator[list[tuple[str, str, str, list[float]]]]:
    """memory_vectors rows of live-or-not memories that still exist, as (memory_id, model, user_id, vector)."""
    if not await _legacy_table_exists():
        return
    after_id, after_model = "", ""
    while True:
        async with memory_session() as session:
            rows = (
                await session.execute(
                    text(
                        f"SELECT v.memory_id::text, v.model, v.user_id, v.vector FROM {LEGACY_TABLE} v "  # noqa: S608 -- constant table name
                        "JOIN memories m ON m.id = v.memory_id "
                        "WHERE (v.memory_id::text, v.model) > (:id, :model) "
                        "AND (CAST(:user_id AS text) IS NULL OR v.user_id = :user_id) "
                        "ORDER BY v.memory_id::text, v.model LIMIT :n"
                    ),
                    {"id": after_id, "model": after_model, "n": PAGE, "user_id": user_id},
                )
            ).all()
        if not rows:
            return
        after_id, after_model = rows[-1][0], rows[-1][1]
        yield [
            (memory_id, model, owner, np.frombuffer(blob, dtype="<f4").astype(float).tolist())
            for memory_id, model, owner, blob in rows
        ]


async def _copy_packed(user_id: str | None, *, dry_run: bool) -> Tally:
    """Step 1: memory_vectors rows into memory_embeddings, vectors untouched."""
    tally = Tally()
    async for rows in _packed_pages(user_id):
        tally.seen += len(rows)
        by_model: dict[str, list[tuple[str, str, list[float]]]] = {}
        for memory_id, model, owner, vector in rows:
            by_model.setdefault(model, []).append((memory_id, owner, vector))
        for model, entries in by_model.items():
            present = await _present(_memories_present, model, [entry[0] for entry in entries])
            missing = [entry for entry in entries if entry[0] not in present]
            tally.present += len(entries) - len(missing)
            tally.copy += len(missing)
            if dry_run or not missing:
                continue
            by_user: dict[str, list[tuple[uuid.UUID, list[float]]]] = {}
            for memory_id, owner, vector in missing:
                by_user.setdefault(owner, []).append((uuid.UUID(memory_id), vector))
            for owner, vectors in by_user.items():
                await vector_store.upsert_memories(owner, model, vectors)
            tally.written += len(missing)
    return tally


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


async def _chunk_pages(
    legacy: AsyncCollection | None, user_id: str | None
) -> AsyncIterator[list[Item]]:
    if legacy is None:
        return
    offset = 0
    while True:
        page = await legacy.get(
            limit=PAGE,
            offset=offset,
            where={"user_id": user_id} if user_id else None,
            include=["documents", "metadatas", "embeddings"],
        )
        if not page["ids"]:
            return
        offset += len(page["ids"])
        documents = page["documents"] or []
        metadatas = page["metadatas"] or []
        embeddings = page["embeddings"] if page["embeddings"] is not None else []
        items: list[Item] = []
        for chunk_id, document, metadata, vector in zip(
            page["ids"], documents, metadatas, embeddings, strict=True
        ):
            owner = str(metadata["user_id"])
            # Chunk ids are {user_id}:{source_id}:{index}, ingestion's own format.
            source_id = chunk_id[len(owner) + 1 :].rsplit(":", 1)[0]
            items.append(
                Item(
                    id=chunk_id,
                    user_id=owner,
                    text=document or "",
                    vector=[float(x) for x in vector],
                    day=date.fromisoformat(str(metadata["date"])),
                    source_id=source_id,
                )
            )
        yield items


async def _fill(source: Source, *, model: str, dry_run: bool) -> Tally:
    tally = Tally()
    async for items in source.pages:
        tally.seen += len(items)
        ids = [item.id for item in items]
        present = await _present(source.present_query, model, ids)
        if source.count_packed:
            present |= await _packed_present(model, ids)
        missing = [item for item in items if item.id not in present and item.text]
        tally.present += len(items) - len(missing)
        if not missing:
            continue
        reusable: dict[str, list[float]] = {}
        if source.reuse_carried:
            reusable = {item.id: item.vector for item in missing if item.vector is not None}
        reusable |= await _legacy_vectors(
            source.reuse_from, [item.id for item in missing if item.id not in reusable]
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
        print(f"  {source.name}: {tally.written} written", flush=True)
    return tally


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


def _chunk_writer(model: str) -> Writer:
    async def write(owner: str, items: list[Item], vectors: list[list[float]]) -> None:
        chunks: list[ConversationChunk] = []
        for item, vector in zip(items, vectors, strict=True):
            if item.day is None:
                raise ValueError(f"conversation chunk {item.id} has no date")
            chunks.append(
                ConversationChunk(
                    id=item.id,
                    source_id=item.source_id,
                    date=item.day,
                    content=item.text,
                    embedding=vector,
                )
            )
        await vector_store.upsert_conversation_chunks(owner, model, chunks)

    return write


async def run(
    apply: bool, *, drop_legacy: bool = False, user_id: str | None = None
) -> dict[str, Tally]:
    """Fill (without apply only measure) every memory vector of the active model; a release step."""
    model = active_model().name
    reuse = model == LEGACY_CHROMA_MODEL
    measure_only = not apply or drop_legacy
    legacy_memories = await _legacy_collection(LEGACY_CHROMA_MEMORIES_COLLECTION)
    legacy_chunks = await _legacy_collection(LEGACY_CHROMA_CONVERSATION_CHUNKS_COLLECTION)

    tallies = {
        LEGACY_TABLE: await _copy_packed(user_id, dry_run=measure_only),
    }
    sources = (
        Source(
            "memories",
            _memory_pages(user_id),
            _memories_present,
            _memory_writer(model),
            reuse_from=legacy_memories if reuse else None,
            count_packed=True,
        ),
        Source("episodes", _episode_pages(user_id), _episodes_present, _episode_writer(model)),
        Source(
            "conversation_chunks",
            _chunk_pages(legacy_chunks, user_id),
            _chunks_present,
            _chunk_writer(model),
            reuse_carried=reuse,
        ),
    )
    for source in sources:
        tallies[source.name] = await _fill(source, model=model, dry_run=measure_only)

    price = USD_PER_MILLION_TOKENS.get(model, 0.0)
    print(f"model={model} reuse_legacy_vectors={reuse} legacy_table={await _legacy_table_exists()}")
    for name, tally in tallies.items():
        tokens = tally.embed_chars // CHARS_PER_TOKEN
        print(
            f"{name}: seen={tally.seen} present={tally.present} copy={tally.copy} "
            f"embed={tally.embed} written={tally.written} est_tokens={tokens} "
            f"est_usd={tokens * price / 1_000_000:.4f}"
        )

    if drop_legacy:
        missing = sum(
            tally.copy + tally.embed for name, tally in tallies.items() if name != LEGACY_TABLE
        )
        if missing:
            raise SystemExit(
                f"refusing --drop-legacy: {missing} vectors still missing; run the fill first"
            )
        client = await ChromaClient.get_client()
        for base in LEGACY_CHROMA_COLLECTIONS:
            if await _legacy_collection(base) is not None:
                await client.delete_collection(_legacy_name(base))
                print(f"dropped chroma {_legacy_name(base)}")
        async with memory_session() as session:
            await session.execute(text(f"DROP TABLE IF EXISTS {LEGACY_TABLE}"))
            await session.commit()
        print(f"dropped table {LEGACY_TABLE}")
    return tallies


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="measure only; write nothing")
    group.add_argument(
        "--drop-legacy", action="store_true", help="drop the legacy stores once nothing is missing"
    )
    parser.add_argument("--user-id", help="only this user (default: all users)")
    args = parser.parse_args()
    if args.drop_legacy and args.user_id:
        parser.error("--drop-legacy drops whole stores; it cannot be scoped to one user")

    boot_process()
    await run(not args.dry_run, drop_legacy=args.drop_legacy, user_id=args.user_id)


if __name__ == "__main__":
    asyncio.run(main())
