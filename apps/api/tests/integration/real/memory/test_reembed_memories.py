"""The GAIA Cloud cutover re-embed: real Postgres and Chroma, the hosted embedder doubled.

Seeds a user on the local model (what prod holds today), switches the deployment
to hosted embeddings, then drives scripts.reembed_memories the way the deploy
runbook does: dry run, fill, rerun, drop the legacy collections.
"""

from dataclasses import replace
import uuid

from chromadb.api import AsyncClientAPI
from chromadb.errors import NotFoundError
import pytest

from app.config.deployment import DeploymentProfile
from app.config.settings import settings
from app.constants.memory import (
    CHROMA_CONVERSATION_CHUNKS_COLLECTION,
    CHROMA_MEMORIES_COLLECTION,
    HOSTED_EMBEDDING_MODEL,
    LOCAL_EMBEDDING_MODEL,
    EmbeddingModel,
)
from app.memory import chroma_store, hosted_embeddings
from app.memory.chroma_store import MEMORY_COLLECTIONS, collection_name
from scripts import reembed_memories
from tests.integration.real.memory.store import seed_memories

pytestmark = pytest.mark.memory

FACTS = ["Arjun's sister lives in Pune.", "Arjun is allergic to peanuts."]
CHUNK = "user: book the dentist for friday\nassistant: booked for 10am"


@pytest.fixture
def isolated_collections(monkeypatch: pytest.MonkeyPatch) -> str:
    """Give this test its own collection names: --drop-legacy deletes whole collections."""
    suffix = f"_reembed{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(chroma_store, "CHROMA_COLLECTION_SUFFIX", suffix)
    return suffix


@pytest.fixture
def embedded_by_openai(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stand in for OpenAI: deterministic vectors of the hosted model's size; records every text."""
    texts: list[str] = []

    async def embed_documents(batch: list[str]) -> list[list[float]]:
        texts.extend(batch)
        return [[float(len(text) % 7 + 1)] * HOSTED_EMBEDDING_MODEL.dims for text in batch]

    monkeypatch.setattr(hosted_embeddings, "embed_documents", embed_documents)
    return texts


def _switch_to_hosted(monkeypatch: pytest.MonkeyPatch) -> None:
    profile = replace(settings.deployment, hosted_embeddings=True)

    def _deployment(_self: object) -> DeploymentProfile:
        return profile

    monkeypatch.setattr(type(settings), "deployment", property(_deployment))
    chroma_store._loop_states.clear()


async def _ids(client: AsyncClientAPI, base: str, model: EmbeddingModel, user_id: str) -> set[str]:
    try:
        collection = await client.get_collection(collection_name(base, model))
    except NotFoundError:
        return set()
    return set((await collection.get(where={"user_id": user_id}, include=[]))["ids"])


@pytest.mark.usefixtures("isolated_collections")
async def test_the_cutover_fills_the_hosted_collections_once_and_drops_the_legacy_ones(
    memory_user: str,
    chroma: AsyncClientAPI,
    embedded_by_openai: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = await seed_memories(memory_user, [{"content": fact} for fact in FACTS])
    chunk_id = f"{memory_user}:conv-1:0"
    await chroma_store.upsert_conversation_chunks(
        [
            {
                "id": chunk_id,
                "embedding": [0.1] * LOCAL_EMBEDDING_MODEL.dims,
                "document": CHUNK,
                "metadata": {"user_id": memory_user, "date": "2026-12-01"},
            }
        ]
    )
    _switch_to_hosted(monkeypatch)

    with pytest.raises(SystemExit, match="still missing"):
        await reembed_memories.run(dry_run=False, drop_legacy=True, user_id=memory_user)

    planned = await reembed_memories.run(dry_run=True, drop_legacy=False, user_id=memory_user)
    assert planned[CHROMA_MEMORIES_COLLECTION].missing == len(FACTS)
    assert planned[CHROMA_CONVERSATION_CHUNKS_COLLECTION].missing == 1
    assert planned[CHROMA_CONVERSATION_CHUNKS_COLLECTION].missing_chars == len(CHUNK)
    assert embedded_by_openai == []
    assert (
        await _ids(chroma, CHROMA_MEMORIES_COLLECTION, HOSTED_EMBEDDING_MODEL, memory_user) == set()
    )

    filled = await reembed_memories.run(dry_run=False, drop_legacy=False, user_id=memory_user)
    assert filled[CHROMA_MEMORIES_COLLECTION].written == len(FACTS)
    assert filled[CHROMA_CONVERSATION_CHUNKS_COLLECTION].written == 1
    assert sorted(embedded_by_openai) == sorted([*FACTS, CHUNK])
    assert await _ids(chroma, CHROMA_MEMORIES_COLLECTION, HOSTED_EMBEDDING_MODEL, memory_user) == {
        str(record.id) for record in records
    }
    assert await _ids(
        chroma, CHROMA_CONVERSATION_CHUNKS_COLLECTION, HOSTED_EMBEDDING_MODEL, memory_user
    ) == {chunk_id}
    assert await _ids(chroma, CHROMA_MEMORIES_COLLECTION, LOCAL_EMBEDDING_MODEL, memory_user) == {
        str(record.id) for record in records
    }, "the fill must never touch the legacy collections"

    rerun = await reembed_memories.run(dry_run=False, drop_legacy=False, user_id=memory_user)
    assert all(tally.written == 0 for tally in rerun.values())
    assert len(embedded_by_openai) == len(FACTS) + 1

    await reembed_memories.run(dry_run=False, drop_legacy=True, user_id=memory_user)
    for base in MEMORY_COLLECTIONS:
        with pytest.raises(NotFoundError):
            await chroma.get_collection(collection_name(base, LOCAL_EMBEDDING_MODEL))
    assert await _ids(chroma, CHROMA_MEMORIES_COLLECTION, HOSTED_EMBEDDING_MODEL, memory_user) == {
        str(record.id) for record in records
    }
