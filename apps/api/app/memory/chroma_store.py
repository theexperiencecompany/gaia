"""ChromaDB vector store for the memory engine.

Owns the memory collections (gaia_memories for atomic facts, gaia_memory_episodes
for daily-journal summaries, gaia_conversation_chunks for verbatim turns), one set
per embedding model. Reads and writes go to the active model's set; hard deletes
reach every set that exists, so a model switch never strands a deleted user's
vectors. Embeddings are computed by app.memory.embeddings and passed explicitly.
"""

import asyncio
from collections.abc import Mapping, Sequence
import threading
from typing import Any, TypedDict, cast

from chromadb.api.models.AsyncCollection import AsyncCollection
from chromadb.api.types import GetResult, Metadata, QueryResult
from chromadb.errors import NotFoundError

from app.constants.chroma import CHROMA_COLLECTION_SUFFIX
from app.constants.memory import (
    CHROMA_CONVERSATION_CHUNKS_COLLECTION,
    CHROMA_MEMORIES_COLLECTION,
    CHROMA_MEMORY_EPISODES_COLLECTION,
    HOSTED_EMBEDDING_MODEL,
    LOCAL_EMBEDDING_MODEL,
    EmbeddingModel,
)
from app.db.chroma.chromadb import ChromaClient
from app.db.chroma.noop_embedding import NoOpEmbeddingFunction
from app.memory.embeddings import active_model

MEMORY_COLLECTIONS = (
    CHROMA_MEMORIES_COLLECTION,
    CHROMA_MEMORY_EPISODES_COLLECTION,
    CHROMA_CONVERSATION_CHUNKS_COLLECTION,
)

# Collections are cached per event loop: an asyncio.Lock and Chroma's async
# client bind to the loop that first uses them. The owning loop is stored so
# closed loops are evicted on access, under one lock shared with get-or-create.
_loop_states: dict[
    int, tuple[dict[str, AsyncCollection], asyncio.Lock, asyncio.AbstractEventLoop]
] = {}
_loop_states_lock = threading.Lock()


def _loop_state() -> tuple[dict[str, AsyncCollection], asyncio.Lock]:
    """Return the collection cache and creation lock for the running event loop."""
    loop = asyncio.get_running_loop()
    with _loop_states_lock:
        for key, (_, _, owner) in list(_loop_states.items()):
            if owner.is_closed():
                del _loop_states[key]
        loop_id = id(loop)
        entry = _loop_states.get(loop_id)
        if entry is None:
            entry = ({}, asyncio.Lock(), loop)
            _loop_states[loop_id] = entry
        return entry[0], entry[1]


class MemoryVectorMetadata(TypedDict):
    """Metadata stored alongside each memory vector, used for filtering."""

    user_id: str
    kind: str
    category_path: str
    is_latest: bool
    is_forgotten: bool


class MemoryVectorItem(TypedDict):
    """One memory fact ready for vector upsert."""

    id: str
    embedding: list[float]
    document: str
    metadata: MemoryVectorMetadata


class EpisodeVectorMetadata(TypedDict):
    """Metadata stored alongside each episode-summary vector."""

    user_id: str
    date: str  # ISO date (YYYY-MM-DD)


class EpisodeVectorItem(TypedDict):
    """One daily-episode summary ready for vector upsert."""

    id: str
    embedding: list[float]
    document: str
    metadata: EpisodeVectorMetadata


class ConversationChunkMetadata(TypedDict):
    """Metadata stored alongside each raw conversation chunk vector."""

    user_id: str
    date: str  # ISO date (YYYY-MM-DD)


class ConversationChunkItem(TypedDict):
    """One verbatim conversation chunk ready for vector upsert."""

    id: str
    embedding: list[float]
    document: str
    metadata: ConversationChunkMetadata


def _as_metadata(metadata: Mapping[str, object]) -> Metadata:
    """Convert a metadata TypedDict to Chroma's Metadata mapping.

    The cast is safe — both TypedDicts only contain str/bool values — but
    mypy cannot prove it because TypedDict values widen to object.
    """
    return cast(Metadata, dict(metadata))


async def _get_collection(name: str) -> AsyncCollection:
    """Get (and cache) a memory collection, creating it if missing."""
    _collections, _collections_lock = _loop_state()
    if name in _collections:
        return _collections[name]

    async with _collections_lock:
        if name in _collections:
            return _collections[name]

        client = await ChromaClient.get_client()
        try:
            # Atomic server-side get-or-create: a check-then-create races when
            # several processes share one Chroma server (xdist, cold-start).
            collection = await client.get_or_create_collection(
                name=name,
                metadata={"hnsw:space": "cosine"},
                embedding_function=NoOpEmbeddingFunction(),
            )
        except ValueError:
            # ChromaDB 1.x rejects a new embedding function when a different one
            # is already persisted in the collection config; embeddings are
            # passed explicitly anyway, so plain get is safe.
            collection = await client.get_collection(name=name)

        _collections[name] = collection
        return collection


def collection_name(base: str, model: EmbeddingModel) -> str:
    """Return the collection holding model's vectors for the base name, in this CI lane."""
    return base + model.collection_suffix + CHROMA_COLLECTION_SUFFIX


async def _active(base: str) -> AsyncCollection:
    return await _get_collection(collection_name(base, active_model()))


async def _every_existing(base: str) -> list[AsyncCollection]:
    """Return the base name's collection for every model that has one."""
    client = await ChromaClient.get_client()
    collections: list[AsyncCollection] = []
    for name in sorted(
        {collection_name(base, m) for m in (LOCAL_EMBEDDING_MODEL, HOSTED_EMBEDDING_MODEL)}
    ):
        try:
            collections.append(await client.get_collection(name=name))
        except NotFoundError:
            continue
    return collections


async def _clamp_n_results(collection: AsyncCollection, n: int) -> int:
    """Clamp a requested result count to what the collection actually holds.

    ChromaDB raises when n_results exceeds the number of stored vectors —
    the common case for a brand-new user whose collection has fewer than the
    requested candidate count. Clamping (and returning 0 for an empty
    collection) keeps recall and reconciliation working from the first turn.
    """
    count = await collection.count()
    return min(n, count)


async def upsert_memories(items: list[MemoryVectorItem]) -> None:
    """Upsert memory vectors with their filterable metadata."""
    if not items:
        return
    collection = await _active(CHROMA_MEMORIES_COLLECTION)
    embeddings: list[Sequence[float] | Sequence[int]] = [item["embedding"] for item in items]
    await collection.upsert(
        ids=[item["id"] for item in items],
        embeddings=embeddings,
        documents=[item["document"] for item in items],
        metadatas=[_as_metadata(item["metadata"]) for item in items],
    )


async def query_similar(
    user_id: str,
    embedding: list[float],
    n: int,
    only_latest: bool = True,
    ids: Sequence[str] | None = None,
) -> list[tuple[str, float]]:
    """Return up to n (memory_id, cosine_similarity) for a user, best first.

    Forgotten memories are always excluded; only_latest additionally
    restricts to the head of each supersession chain, ids to those memories.
    """
    collection = await _active(CHROMA_MEMORIES_COLLECTION)
    n_results = await _clamp_n_results(collection, n)
    if n_results == 0:
        return []

    conditions: list[dict[str, Any]] = [
        {"user_id": user_id},
        {"is_forgotten": False},
    ]
    if only_latest:
        conditions.append({"is_latest": True})

    query_embeddings: list[Sequence[float] | Sequence[int]] = [embedding]
    result: QueryResult = await collection.query(
        query_embeddings=query_embeddings,
        n_results=n_results,
        ids=list(ids) if ids is not None else None,
        where={"$and": conditions},
        include=["distances"],
    )
    hit_ids = result["ids"][0]
    distances = (result.get("distances") or [[]])[0]
    # Cosine distance -> similarity.
    return [(memory_id, 1.0 - distance) for memory_id, distance in zip(hit_ids, distances)]


async def set_memory_flags(
    memory_id: str,
    *,
    is_latest: bool | None = None,
    is_forgotten: bool | None = None,
) -> None:
    """Update lineage/forgetting flags on a memory vector's metadata."""
    if is_latest is None and is_forgotten is None:
        return
    collection = await _active(CHROMA_MEMORIES_COLLECTION)
    existing: GetResult = await collection.get(ids=[memory_id], include=["metadatas"])
    metadatas = existing.get("metadatas") or []
    if not existing["ids"] or not metadatas:
        return

    metadata = dict(metadatas[0])
    if is_latest is not None:
        metadata["is_latest"] = is_latest
    if is_forgotten is not None:
        metadata["is_forgotten"] = is_forgotten
    await collection.update(ids=[memory_id], metadatas=[metadata])


async def delete_ids(ids: list[str]) -> None:
    """Hard-delete memory vectors by id."""
    if not ids:
        return
    for collection in await _every_existing(CHROMA_MEMORIES_COLLECTION):
        await collection.delete(ids=ids)


async def delete_user(user_id: str) -> None:
    """Hard-delete all of a user's vectors from every collection (full wipe)."""
    for base in MEMORY_COLLECTIONS:
        for collection in await _every_existing(base):
            await collection.delete(where={"user_id": user_id})


async def delete_conversation_chunks(user_id: str, source_id: str) -> None:
    """Hard-delete the verbatim chunks of one conversation, by id prefix {user_id}:{source_id}.

    Called when a memory sourced from that conversation is forgotten, so the
    original sentence doesn't stay quotable via conversation search forever.
    """
    prefix = f"{user_id}:{source_id}:"
    for collection in await _every_existing(CHROMA_CONVERSATION_CHUNKS_COLLECTION):
        result: GetResult = await collection.get(where={"user_id": user_id}, include=[])
        ids = [chunk_id for chunk_id in result["ids"] if chunk_id.startswith(prefix)]
        if ids:
            await collection.delete(ids=ids)


async def upsert_conversation_chunks(items: list[ConversationChunkItem]) -> None:
    """Upsert raw conversation chunk vectors (verbatim retention tier)."""
    if not items:
        return
    collection = await _active(CHROMA_CONVERSATION_CHUNKS_COLLECTION)
    embeddings: list[Sequence[float] | Sequence[int]] = [item["embedding"] for item in items]
    await collection.upsert(
        ids=[item["id"] for item in items],
        embeddings=embeddings,
        documents=[item["document"] for item in items],
        metadatas=[_as_metadata(item["metadata"]) for item in items],
    )


async def query_conversation_chunks(
    user_id: str,
    embedding: list[float],
    n: int,
) -> list[tuple[str, str, float]]:
    """Return up to n (date, chunk_text, similarity) for a user, best first."""
    collection = await _active(CHROMA_CONVERSATION_CHUNKS_COLLECTION)
    n_results = await _clamp_n_results(collection, n)
    if n_results == 0:
        return []
    query_embeddings: list[Sequence[float] | Sequence[int]] = [embedding]
    result: QueryResult = await collection.query(
        query_embeddings=query_embeddings,
        n_results=n_results,
        where={"user_id": user_id},
        include=["documents", "metadatas", "distances"],
    )
    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    hits: list[tuple[str, str, float]] = []
    for document, metadata, distance in zip(documents, metadatas, distances):
        # Every chunk is written by upsert_conversation_chunks with this shape.
        chunk: ConversationChunkMetadata = cast(ConversationChunkMetadata, metadata)
        hits.append((chunk["date"], document, 1.0 - distance))
    return hits


async def upsert_episode(item: EpisodeVectorItem) -> None:
    """Upsert a daily-episode summary vector."""
    collection = await _active(CHROMA_MEMORY_EPISODES_COLLECTION)
    embeddings: list[Sequence[float] | Sequence[int]] = [item["embedding"]]
    await collection.upsert(
        ids=[item["id"]],
        embeddings=embeddings,
        documents=[item["document"]],
        metadatas=[_as_metadata(item["metadata"])],
    )


async def query_episodes(
    user_id: str,
    embedding: list[float],
    n: int,
) -> list[tuple[str, float]]:
    """Return up to n (episode_id, cosine_similarity) for a user, best first."""
    collection = await _active(CHROMA_MEMORY_EPISODES_COLLECTION)
    n_results = await _clamp_n_results(collection, n)
    if n_results == 0:
        return []

    query_embeddings: list[Sequence[float] | Sequence[int]] = [embedding]
    result: QueryResult = await collection.query(
        query_embeddings=query_embeddings,
        n_results=n_results,
        where={"user_id": user_id},
        include=["distances"],
    )
    ids = result["ids"][0]
    distances = (result.get("distances") or [[]])[0]
    return [(episode_id, 1.0 - distance) for episode_id, distance in zip(ids, distances)]
