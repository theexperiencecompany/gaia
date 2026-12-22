"""The catalog store answers from a document's words until the document is embedded."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

from langgraph.store.base import PutOp, SearchItem
import pytest
from tests.helpers import unchecked

from app.db.vector import catalog_store
from app.db.vector.catalog_store import CatalogEmbedder, CatalogStore

pytestmark = pytest.mark.usefixtures("pg_engine")

DIMENSIONS = 1024
SPACE = "general"


def _axis(position: int) -> list[float]:
    return [1.0 if i == position else 0.0 for i in range(DIMENSIONS)]


class _HeldEmbeddings:
    """Embeds queries at once and documents only when released, or never when broken."""

    def __init__(self) -> None:
        self.asked = asyncio.Event()
        self.release = asyncio.Event()
        self.fails = False

    async def aembed_query(self, text: str) -> list[float]:
        return _axis(0)

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        self.asked.set()
        await self.release.wait()
        if self.fails:
            raise ConnectionError("embedder down")
        return [_axis(0 if "remind" in text.lower() else 1) for text in texts]


@pytest.fixture
def embeddings(monkeypatch: pytest.MonkeyPatch) -> _HeldEmbeddings:
    held = _HeldEmbeddings()
    embedder = CatalogEmbedder("held", unchecked(held))  # only the two async embeds the store calls
    monkeypatch.setattr(catalog_store, "catalog_embedder", AsyncMock(return_value=embedder))
    return held


def _tool(key: str, description: str, space: str = SPACE) -> PutOp:
    return PutOp(
        namespace=(space,), key=key, value={"description": description}, index=["description"]
    )


TOOLS = [
    _tool("create_reminder", "Remind the user at a time"),
    _tool("web_search", "Search the web for a page"),
]


async def _search(
    store: CatalogStore, query: str, limit: int = 5, space: str = SPACE
) -> list[SearchItem]:
    return await store.asearch((space,), query=query, limit=limit)


async def _start_sync(
    store: CatalogStore, docs: list[PutOp], embeddings: _HeldEmbeddings
) -> asyncio.Task[object]:
    async def sync() -> object:
        return await store.sync(docs, namespaces=[SPACE])

    embeddings.asked.clear()
    task = asyncio.create_task(sync())
    await asyncio.wait_for(embeddings.asked.wait(), timeout=10)
    return task


async def test_a_search_during_the_seed_finds_tools_by_their_words_then_by_vector(
    embeddings: _HeldEmbeddings,
) -> None:
    store = CatalogStore()
    seeding = await _start_sync(store, TOOLS, embeddings)

    before = datetime.now(UTC)
    during = await _search(store, "search web pages")
    assert before <= during[0].created_at <= datetime.now(UTC)
    assert during[0].updated_at == during[0].created_at
    assert [(hit.key, hit.value) for hit in during] == [
        ("web_search", {"description": "Search the web for a page"})
    ]
    assert during[0].score == pytest.approx(2 / 3)
    assert await _search(store, "calendar") == []
    assert await _search(store, "web", space="todos") == []

    embeddings.release.set()
    await asyncio.wait_for(seeding, timeout=10)

    after = await _search(store, "search web pages")
    assert [(hit.key, hit.score) for hit in after] == [
        ("create_reminder", pytest.approx(1.0)),
        ("web_search", pytest.approx(0.0)),
    ]


async def test_a_tool_stops_matching_by_words_once_it_is_embedded(
    embeddings: _HeldEmbeddings,
) -> None:
    store = CatalogStore()
    embeddings.release.set()
    await store.sync([TOOLS[1], _tool("play_music", "Play a song")], namespaces=[SPACE])

    hits = await _search(store, "web song", limit=1)
    assert [hit.score for hit in hits] == [pytest.approx(0.0)]


async def test_an_updated_tool_is_found_once_while_its_new_text_waits(
    embeddings: _HeldEmbeddings,
) -> None:
    store = CatalogStore()
    embeddings.release.set()
    await store.sync(TOOLS, namespaces=[SPACE])
    embeddings.release.clear()

    changed = [_tool("create_reminder", "Remind the user twice"), TOOLS[1]]
    seeding = await _start_sync(store, changed, embeddings)
    hits = await _search(store, "remind user twice")
    assert sorted(hit.key for hit in hits) == ["create_reminder", "web_search"]

    embeddings.release.set()
    await asyncio.wait_for(seeding, timeout=10)


async def test_the_best_matches_fill_the_limit_across_both_kinds(
    embeddings: _HeldEmbeddings,
) -> None:
    store = CatalogStore()
    embeddings.release.set()
    await store.sync(TOOLS, namespaces=[SPACE])
    embeddings.release.clear()

    seeding = await _start_sync(store, [*TOOLS, _tool("play_music", "Play a song")], embeddings)
    hits = await _search(store, "play music tonight", limit=2)
    assert [hit.key for hit in hits] == ["create_reminder", "play_music"]

    embeddings.release.set()
    await asyncio.wait_for(seeding, timeout=10)


async def test_words_still_find_a_tool_whose_embedding_failed(embeddings: _HeldEmbeddings) -> None:
    store = CatalogStore()
    embeddings.fails = True
    embeddings.release.set()
    with pytest.raises(ConnectionError):
        await store.sync(TOOLS, namespaces=[SPACE])

    assert [hit.key for hit in await _search(store, "reminder")] == ["create_reminder"]


async def test_a_removed_tool_is_not_found_by_its_words(embeddings: _HeldEmbeddings) -> None:
    store = CatalogStore()
    embeddings.fails = True
    embeddings.release.set()
    with pytest.raises(ConnectionError):
        await store.sync(TOOLS, namespaces=[SPACE])

    await store.adelete((SPACE,), "create_reminder")
    assert await _search(store, "reminder") == []
    await store.delete_namespace(SPACE)
    assert await _search(store, "web") == []
