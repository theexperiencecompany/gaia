"""The pgvector cutover: real Postgres (pgvector) and Chroma, legacy stores seeded the way prod holds them.

Each test gets its own legacy Chroma collections and its own legacy memory_vectors
table, because --drop-legacy deletes whole stores. The cutover runs exactly as the
deploy steps do: drop refused, dry run, fill, rerun, drop.
"""

import asyncio
from collections.abc import AsyncGenerator
import contextlib
from dataclasses import replace
from datetime import date
import uuid

import chromadb
from chromadb.api import AsyncClientAPI
from chromadb.errors import NotFoundError
import numpy as np
import pytest
from sqlalchemy import select, text

from app.config.deployment import DeploymentProfile
from app.config.settings import settings
from app.constants.memory import (
    HOSTED_EMBEDDING_MODEL,
    LEGACY_CHROMA_CONVERSATION_CHUNKS_COLLECTION,
    LEGACY_CHROMA_MEMORIES_COLLECTION,
    LOCAL_EMBEDDING_MODEL,
)
from app.db.chroma.chromadb import ChromaClient
from app.memory import hosted_embeddings, pg_store, vector_store
from app.memory.embeddings import embed_local_sync
from app.memory.engine import memory_engine
from app.memory.pg_store._session import memory_session
from app.models.memory_db_models import MemoryConversationChunk, MemoryEmbedding
from scripts import reembed_memories
from tests.integration.real.memory.store import seed_memories

pytestmark = pytest.mark.memory

FACTS = ["Arjun's sister lives in Pune.", "Arjun is allergic to peanuts."]
CHUNK = "user: book the dentist for friday\nassistant: booked for 10am"
CHUNK_DAY = date(2026, 12, 1)
SUMMARY = "Planned the Lisbon trip and booked the dentist."


def _hosted_vector(text_: str) -> list[float]:
    """Return a deterministic stand-in for an OpenAI vector, distinct per text."""
    rng = np.random.default_rng(abs(hash(text_)) % (2**32))
    vector = rng.standard_normal(HOSTED_EMBEDDING_MODEL.dims)
    return (vector / np.linalg.norm(vector)).tolist()


@pytest.fixture
async def legacy(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[AsyncClientAPI, None]:
    """Give the test its own legacy Chroma collections and memory_vectors table."""
    suffix = f"_cutover{uuid.uuid4().hex[:8]}"
    table = f"memory_vectors{suffix}"
    monkeypatch.setattr(reembed_memories, "CHROMA_COLLECTION_SUFFIX", suffix)
    monkeypatch.setattr(reembed_memories, "LEGACY_TABLE", table)
    client = await chromadb.AsyncHttpClient(
        host=settings.CHROMADB_HOST, port=settings.CHROMADB_PORT
    )

    async def _get_client(*_args: object, **_kwargs: object) -> AsyncClientAPI:
        await asyncio.sleep(0)
        return client

    monkeypatch.setattr(ChromaClient, "get_client", _get_client)
    async with memory_session() as session:
        await session.execute(
            text(
                f"CREATE TABLE {table} (memory_id uuid NOT NULL, model varchar(64) NOT NULL, "
                "user_id varchar NOT NULL, vector bytea NOT NULL, PRIMARY KEY (memory_id, model))"
            )
        )
        await session.commit()
    yield client
    for base in reembed_memories.LEGACY_CHROMA_COLLECTIONS:
        with contextlib.suppress(NotFoundError):
            await client.delete_collection(base + suffix)
    async with memory_session() as session:
        await session.execute(text(f"DROP TABLE IF EXISTS {table}"))
        await session.commit()


def _use_hosted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Switch the deployment to hosted embeddings, with OpenAI doubled; return the texts it embeds."""
    profile = replace(settings.deployment, hosted_embeddings=True)

    def _deployment(_self: object) -> DeploymentProfile:
        return profile

    monkeypatch.setattr(type(settings), "deployment", property(_deployment))
    embedded: list[str] = []

    async def embed_documents(texts: list[str]) -> list[list[float]]:
        embedded.extend(texts)
        return [_hosted_vector(t) for t in texts]

    monkeypatch.setattr(hosted_embeddings, "embed_documents", embed_documents)
    return embedded


async def _seed_legacy(
    client: AsyncClientAPI, user_id: str
) -> tuple[list[uuid.UUID], dict[str, list[float]]]:
    """Memories, an episode summary, a chunk and packed hosted vectors, as prod holds them today."""
    records = await seed_memories(user_id, [{"content": fact} for fact in FACTS])
    # seed_memories wrote pgvector rows; the legacy world had none, so remove them.
    async with memory_session() as session:
        await session.execute(
            MemoryEmbedding.__table__.delete().where(MemoryEmbedding.user_id == user_id)
        )
        await session.commit()

    local_vectors = embed_local_sync([*FACTS, CHUNK])
    memories = await client.get_or_create_collection(
        reembed_memories._legacy_name(LEGACY_CHROMA_MEMORIES_COLLECTION),
        metadata={"hnsw:space": "cosine"},
    )
    await memories.upsert(
        ids=[str(record.id) for record in records],
        embeddings=np.asarray(local_vectors[: len(FACTS)], dtype=np.float32),
        documents=FACTS,
        metadatas=[{"user_id": user_id} for _ in FACTS],
    )
    chunks = await client.get_or_create_collection(
        reembed_memories._legacy_name(LEGACY_CHROMA_CONVERSATION_CHUNKS_COLLECTION),
        metadata={"hnsw:space": "cosine"},
    )
    chunk_id = f"{user_id}:conv-1:0"
    await chunks.upsert(
        ids=[chunk_id],
        embeddings=np.asarray([local_vectors[-1]], dtype=np.float32),
        documents=[CHUNK],
        metadatas=[{"user_id": user_id, "date": CHUNK_DAY.isoformat()}],
    )
    await pg_store.append_episode_entries(
        user_id,
        CHUNK_DAY,
        [{"time": "09:00", "text": "booked the dentist", "source": "conversation"}],
    )
    await pg_store.set_episode_summary(user_id, CHUNK_DAY, SUMMARY)

    packed = {str(records[0].id): _hosted_vector(FACTS[0])}
    async with memory_session() as session:
        await session.execute(
            text(
                f"INSERT INTO {reembed_memories.LEGACY_TABLE} (memory_id, model, user_id, vector) "  # noqa: S608 -- test-owned table name
                "VALUES (:id, :model, :user_id, :vector)"
            ),
            [
                {
                    "id": memory_id,
                    "model": HOSTED_EMBEDDING_MODEL.name,
                    "user_id": user_id,
                    "vector": np.asarray(vector, dtype="<f4").tobytes(),
                }
                for memory_id, vector in packed.items()
            ],
        )
        await session.commit()
    local_by_id = {
        str(record.id): vector for record, vector in zip(records, local_vectors, strict=False)
    }
    local_by_id[chunk_id] = local_vectors[-1]
    return [record.id for record in records], {
        **local_by_id,
        **{f"hosted:{k}": v for k, v in packed.items()},
    }


async def _stored(
    table: type[MemoryEmbedding] | type[MemoryConversationChunk], user_id: str, model: str
) -> dict[str, list[float]]:
    key = MemoryEmbedding.memory_id if table is MemoryEmbedding else MemoryConversationChunk.id
    async with memory_session() as session:
        rows = await session.execute(
            select(key, table.embedding).where(table.user_id == user_id, table.model == model)
        )
        return {str(row_id): [float(x) for x in vector] for row_id, vector in rows}


async def test_self_host_cutover_copies_its_local_vectors_and_recalls_the_same(
    memory_user: str, legacy: AsyncClientAPI
) -> None:
    ids, vectors = await _seed_legacy(legacy, memory_user)

    with pytest.raises(SystemExit, match="still missing"):
        await reembed_memories.run(dry_run=False, drop_legacy=True, user_id=memory_user)

    plan = await reembed_memories.run(dry_run=True, drop_legacy=False, user_id=memory_user)
    assert (
        plan[reembed_memories.LEGACY_TABLE].copy,
        plan["memories"].copy,
        plan["memories"].embed,
    ) == (1, 2, 0)
    assert (plan["conversation_chunks"].copy, plan["conversation_chunks"].embed) == (1, 0)
    assert plan["episodes"].embed == 1
    assert await _stored(MemoryEmbedding, memory_user, LOCAL_EMBEDDING_MODEL.name) == {}

    filled = await reembed_memories.run(dry_run=False, drop_legacy=False, user_id=memory_user)
    assert filled["memories"].written == 2 and filled["conversation_chunks"].written == 1

    local = await _stored(MemoryEmbedding, memory_user, LOCAL_EMBEDDING_MODEL.name)
    for memory_id in map(str, ids):
        np.testing.assert_allclose(local[memory_id], vectors[memory_id], rtol=1e-6)
    hosted = await _stored(MemoryEmbedding, memory_user, HOSTED_EMBEDDING_MODEL.name)
    np.testing.assert_allclose(hosted[str(ids[0])], vectors[f"hosted:{ids[0]}"], rtol=1e-6)
    chunk_rows = await _stored(MemoryConversationChunk, memory_user, LOCAL_EMBEDDING_MODEL.name)
    np.testing.assert_allclose(
        chunk_rows[f"{memory_user}:conv-1:0"], vectors[f"{memory_user}:conv-1:0"], rtol=1e-6
    )

    recalled = await memory_engine.recall(memory_user, "where does my sister live")
    assert "Arjun's sister lives in Pune." in [m.content for m in recalled.memories]
    transcripts = await memory_engine.recall_transcripts(memory_user, "dentist on friday")
    assert transcripts and transcripts[0][1] == CHUNK

    rerun = await reembed_memories.run(dry_run=False, drop_legacy=False, user_id=memory_user)
    assert all(tally.written == 0 for tally in rerun.values())

    await reembed_memories.run(dry_run=False, drop_legacy=True, user_id=memory_user)
    for base in reembed_memories.LEGACY_CHROMA_COLLECTIONS:
        with pytest.raises(NotFoundError):
            await legacy.get_collection(reembed_memories._legacy_name(base))
    assert not await reembed_memories._legacy_table_exists()
    assert set(await _stored(MemoryEmbedding, memory_user, LOCAL_EMBEDDING_MODEL.name)) == set(
        map(str, ids)
    )


async def test_cloud_cutover_copies_the_fast_lane_vectors_and_embeds_only_the_rest(
    memory_user: str, legacy: AsyncClientAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids, vectors = await _seed_legacy(legacy, memory_user)
    embedded = _use_hosted(monkeypatch)

    plan = await reembed_memories.run(dry_run=True, drop_legacy=False, user_id=memory_user)
    assert plan[reembed_memories.LEGACY_TABLE].copy == 1
    assert (plan["memories"].copy, plan["memories"].embed) == (0, 1), (
        "the packed vector covers one fact"
    )
    assert plan["conversation_chunks"].embed == 1
    assert embedded == []

    await reembed_memories.run(dry_run=False, drop_legacy=False, user_id=memory_user)
    assert sorted(embedded) == sorted([FACTS[1], SUMMARY, CHUNK])

    hosted = await _stored(MemoryEmbedding, memory_user, HOSTED_EMBEDDING_MODEL.name)
    np.testing.assert_allclose(hosted[str(ids[0])], vectors[f"hosted:{ids[0]}"], rtol=1e-6)
    np.testing.assert_allclose(hosted[str(ids[1])], _hosted_vector(FACTS[1]), rtol=1e-6)
    chunk_rows = await _stored(MemoryConversationChunk, memory_user, HOSTED_EMBEDDING_MODEL.name)
    np.testing.assert_allclose(
        chunk_rows[f"{memory_user}:conv-1:0"], _hosted_vector(CHUNK), rtol=1e-6
    )

    hits = await vector_store.nearest_memories(
        memory_user, HOSTED_EMBEDDING_MODEL.name, _hosted_vector(FACTS[1]), 5
    )
    assert hits[0][0] == str(ids[1])

    rerun = await reembed_memories.run(dry_run=False, drop_legacy=False, user_id=memory_user)
    assert all(tally.written == 0 for tally in rerun.values())
    assert len(embedded) == 3
