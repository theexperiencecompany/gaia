"""Fill the active embedding model's memory collections; resumable, and never touches the source.

Live memories and episode summaries are embedded from their canonical Postgres
rows. Conversation chunks have no other copy, so they are read from the other
model's (legacy) collection and re-embedded. An id already in the target is
skipped, so a rerun after a kill only does what is left.

    uv run python -m scripts.reembed_memories --dry-run     # counts, size, cost; writes nothing
    uv run python -m scripts.reembed_memories               # fill
    uv run python -m scripts.reembed_memories --drop-legacy # delete legacy collections once complete
"""

import argparse
import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Final
import uuid

sys.path.insert(0, str(Path(__file__).parent.parent))

from chromadb.api.models.AsyncCollection import AsyncCollection
from chromadb.errors import NotFoundError
from sqlalchemy import select

from app.constants.memory import (
    CHROMA_CONVERSATION_CHUNKS_COLLECTION,
    CHROMA_MEMORIES_COLLECTION,
    CHROMA_MEMORY_EPISODES_COLLECTION,
    HOSTED_EMBEDDING_MODEL,
    LOCAL_EMBEDDING_MODEL,
    EmbeddingModel,
)
from app.core.provider_registration import boot_process
from app.db.chroma.chromadb import ChromaClient
from app.memory import chroma_store
from app.memory.chroma_store import (
    ConversationChunkItem,
    EpisodeVectorItem,
    MemoryVectorItem,
    collection_name,
)
from app.memory.embeddings import active_model, embed_batch
from app.memory.pg_store._session import memory_session
from app.models.memory_db_models import MemoryEpisode, MemoryRecord

PAGE: Final = 256
# OpenAI bills tokens; English text averages ~4 characters a token.
CHARS_PER_TOKEN: Final = 4
USD_PER_MILLION_TOKENS: Final = {HOSTED_EMBEDDING_MODEL.name: 0.02}


@dataclass(frozen=True)
class Row:
    """One vector to write: its id, the text embedded, and the metadata stored beside it."""

    id: str
    document: str
    user_id: str
    date: str | None = None
    kind: str | None = None
    category_path: str | None = None


@dataclass
class Tally:
    """What one collection needs and what a run did."""

    source_rows: int = 0
    missing: int = 0
    missing_chars: int = 0
    written: int = 0


def legacy_model(target: EmbeddingModel) -> EmbeddingModel:
    """Return the model whose collections the target is filled from."""
    return LOCAL_EMBEDDING_MODEL if target is HOSTED_EMBEDDING_MODEL else HOSTED_EMBEDDING_MODEL


async def _collection(name: str, *, create: bool) -> AsyncCollection | None:
    client = await ChromaClient.get_client()
    if create:
        return await client.get_or_create_collection(name=name, metadata={"hnsw:space": "cosine"})
    try:
        return await client.get_collection(name=name)
    except NotFoundError:
        return None


async def _memory_pages(user_id: str | None) -> AsyncIterator[list[Row]]:
    after: uuid.UUID | None = None
    while True:
        query = (
            select(MemoryRecord)
            .where(MemoryRecord.is_latest.is_(True), MemoryRecord.is_forgotten.is_(False))
            .order_by(MemoryRecord.id)
            .limit(PAGE)
        )
        if user_id:
            query = query.where(MemoryRecord.user_id == user_id)
        if after is not None:
            query = query.where(MemoryRecord.id > after)
        async with memory_session() as session:
            rows = list((await session.execute(query)).scalars().all())
        if not rows:
            return
        after = rows[-1].id
        yield [
            Row(
                id=str(row.id),
                document=row.content,
                user_id=row.user_id,
                kind=row.kind,
                category_path=row.category_path,
            )
            for row in rows
        ]


async def _episode_pages(user_id: str | None) -> AsyncIterator[list[Row]]:
    after: uuid.UUID | None = None
    while True:
        query = (
            select(MemoryEpisode)
            .where(MemoryEpisode.summary.is_not(None))
            .order_by(MemoryEpisode.id)
            .limit(PAGE)
        )
        if user_id:
            query = query.where(MemoryEpisode.user_id == user_id)
        if after is not None:
            query = query.where(MemoryEpisode.id > after)
        async with memory_session() as session:
            episodes = list((await session.execute(query)).scalars().all())
        if not episodes:
            return
        after = episodes[-1].id
        yield [
            Row(
                id=f"{episode.user_id}:{episode.date.isoformat()}",
                document=episode.summary or "",
                user_id=episode.user_id,
                date=episode.date.isoformat(),
            )
            for episode in episodes
            if episode.summary
        ]


async def _chunk_pages(
    legacy: AsyncCollection | None, user_id: str | None
) -> AsyncIterator[list[Row]]:
    if legacy is None:
        return
    offset = 0
    while True:
        page = await legacy.get(
            limit=PAGE,
            offset=offset,
            where={"user_id": user_id} if user_id else None,
            include=["documents", "metadatas"],
        )
        if not page["ids"]:
            return
        offset += len(page["ids"])
        documents = page["documents"] or []
        metadatas = page["metadatas"] or []
        yield [
            Row(
                id=chunk_id,
                document=document or "",
                user_id=str(metadata["user_id"]),
                date=str(metadata["date"]),
            )
            for chunk_id, document, metadata in zip(page["ids"], documents, metadatas, strict=True)
        ]


async def _write(base: str, rows: Sequence[Row], vectors: list[list[float]]) -> None:
    if base == CHROMA_MEMORIES_COLLECTION:
        memories: list[MemoryVectorItem] = [
            {
                "id": row.id,
                "embedding": vector,
                "document": row.document,
                "metadata": {
                    "user_id": row.user_id,
                    "kind": row.kind or "",
                    "category_path": row.category_path or "",
                    "is_latest": True,
                    "is_forgotten": False,
                },
            }
            for row, vector in zip(rows, vectors, strict=True)
        ]
        await chroma_store.upsert_memories(memories)
    elif base == CHROMA_MEMORY_EPISODES_COLLECTION:
        for row, vector in zip(rows, vectors, strict=True):
            episode: EpisodeVectorItem = {
                "id": row.id,
                "embedding": vector,
                "document": row.document,
                "metadata": {"user_id": row.user_id, "date": row.date or ""},
            }
            await chroma_store.upsert_episode(episode)
    else:
        chunks: list[ConversationChunkItem] = [
            {
                "id": row.id,
                "embedding": vector,
                "document": row.document,
                "metadata": {"user_id": row.user_id, "date": row.date or ""},
            }
            for row, vector in zip(rows, vectors, strict=True)
        ]
        await chroma_store.upsert_conversation_chunks(chunks)


async def _fill(
    base: str,
    pages: AsyncIterator[list[Row]],
    target: AsyncCollection | None,
    *,
    dry_run: bool,
) -> Tally:
    tally = Tally()
    async for rows in pages:
        tally.source_rows += len(rows)
        present = (
            set((await target.get(ids=[row.id for row in rows], include=[]))["ids"])
            if target is not None
            else set()
        )
        missing = [row for row in rows if row.id not in present and row.document]
        tally.missing += len(missing)
        tally.missing_chars += sum(len(row.document) for row in missing)
        if dry_run or not missing:
            continue
        await _write(base, missing, await embed_batch([row.document for row in missing]))
        tally.written += len(missing)
        print(f"  {base}: {tally.written} written", flush=True)
    return tally


async def run(*, dry_run: bool, drop_legacy: bool, user_id: str | None) -> dict[str, Tally]:
    """Fill (or with dry_run only measure) every memory collection of the active model."""
    model = active_model()
    legacy = legacy_model(model)
    legacy_chunks_name = collection_name(CHROMA_CONVERSATION_CHUNKS_COLLECTION, legacy)
    legacy_chunks = await _collection(legacy_chunks_name, create=False)
    measure_only = dry_run or drop_legacy
    targets = {
        base: await _collection(collection_name(base, model), create=not measure_only)
        for base in (
            CHROMA_MEMORIES_COLLECTION,
            CHROMA_MEMORY_EPISODES_COLLECTION,
            CHROMA_CONVERSATION_CHUNKS_COLLECTION,
        )
    }
    sources = {
        CHROMA_MEMORIES_COLLECTION: _memory_pages(user_id),
        CHROMA_MEMORY_EPISODES_COLLECTION: _episode_pages(user_id),
        CHROMA_CONVERSATION_CHUNKS_COLLECTION: _chunk_pages(legacy_chunks, user_id),
    }
    tallies = {
        base: await _fill(base, pages, targets[base], dry_run=measure_only)
        for base, pages in sources.items()
    }

    price = USD_PER_MILLION_TOKENS.get(model.name, 0.0)
    print(
        f"model={model.name} legacy={legacy.name} legacy_chunks={'found' if legacy_chunks else 'absent'}"
    )
    for base, tally in tallies.items():
        tokens = tally.missing_chars // CHARS_PER_TOKEN
        print(
            f"{collection_name(base, model)}: source={tally.source_rows} missing={tally.missing} "
            f"written={tally.written} est_tokens={tokens} est_usd={tokens * price / 1_000_000:.4f}"
        )

    if drop_legacy:
        remaining = sum(tally.missing for tally in tallies.values())
        if remaining:
            raise SystemExit(
                f"refusing --drop-legacy: {remaining} vectors still missing; run the fill first"
            )
        client = await ChromaClient.get_client()
        for base in tallies:
            name = collection_name(base, legacy)
            if await _collection(name, create=False) is not None:
                await client.delete_collection(name)
                print(f"dropped {name}")
    return tallies


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="measure only; write nothing")
    group.add_argument(
        "--drop-legacy",
        action="store_true",
        help="delete the legacy collections once nothing is missing",
    )
    parser.add_argument("--user-id", help="only this user (default: all users)")
    args = parser.parse_args()

    boot_process()
    await run(dry_run=args.dry_run, drop_legacy=args.drop_legacy, user_id=args.user_id)


if __name__ == "__main__":
    asyncio.run(main())
