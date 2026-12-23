"""CatalogStore against real Postgres with pgvector; only the embedder is a deterministic stand-in.

The vectors come from a keyword table instead of OpenAI or the local model, so ranking is
exact and repeatable; everything else (SQL, the pgvector cosine scan, upsert, deletes, the
content-hash diff) is the production code on a real database.
"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import cast
from unittest.mock import AsyncMock
import uuid

from langchain_core.embeddings import Embeddings
from langgraph.store.base import GetOp, PutOp, SearchItem, SearchOp
import pytest
from sqlalchemy import delete, event, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.db.tables.vectors import CatalogEmbedding
from app.db.vector import catalog_store
from app.db.vector.catalog_store import CatalogEmbedder, CatalogStore
from tests.helpers import present

pytestmark = pytest.mark.integration

_KEYWORDS = ("email", "calendar", "todo", "weather")


def _vector(text: str) -> list[float]:
    lowered = text.lower()
    counts = [float(lowered.count(word)) for word in _KEYWORDS]
    return counts if any(counts) else [0.01, 0.01, 0.01, 0.01]


class KeywordEmbeddings(Embeddings):
    """The keyword table as an Embeddings; documents records every batch it embeds."""

    def __init__(self) -> None:
        self.documents = AsyncMock(side_effect=lambda texts: [_vector(text) for text in texts])

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError

    def embed_query(self, text: str) -> list[float]:
        raise NotImplementedError

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return cast(list[list[float]], await self.documents(texts))

    async def aembed_query(self, text: str) -> list[float]:
        return _vector(text)


@pytest.fixture
def embedder(monkeypatch: pytest.MonkeyPatch) -> CatalogEmbedder:
    """Replace the catalog embedder with the keyword table; reassign .model to simulate a model change."""
    current = CatalogEmbedder("test-keyword-model", KeywordEmbeddings())

    async def catalog_embedder() -> CatalogEmbedder:
        return current

    monkeypatch.setattr(catalog_store, "catalog_embedder", catalog_embedder)
    return current


@pytest.fixture
def embed_batch_calls(embedder: CatalogEmbedder) -> AsyncMock:
    return cast(KeywordEmbeddings, embedder.embeddings).documents


@pytest.fixture
def namespace() -> str:
    return f"test-{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def store(
    pg_engine: AsyncEngine, namespace: str, embed_batch_calls: AsyncMock
) -> AsyncGenerator[CatalogStore, None]:
    yield CatalogStore()
    async with async_sessionmaker(pg_engine)() as session:
        await session.execute(
            delete(CatalogEmbedding).where(CatalogEmbedding.namespace.like(f"{namespace}%"))
        )
        await session.commit()


def _embedder_of(model: str) -> Callable[[], Awaitable[CatalogEmbedder]]:
    async def catalog_embedder() -> CatalogEmbedder:
        return CatalogEmbedder(model, KeywordEmbeddings())

    return catalog_embedder


def _doc(namespace: str, key: str, description: str) -> PutOp:
    return PutOp(
        namespace=(namespace,), key=key, value={"description": description}, index=["description"]
    )


async def _row_count(pg_engine: AsyncEngine, namespace: str) -> int:
    async with async_sessionmaker(pg_engine)() as session:
        return (
            await session.execute(
                select(func.count()).where(CatalogEmbedding.namespace == namespace)
            )
        ).scalar_one()


async def test_a_search_ranks_the_namespace_by_cosine_similarity(
    store: CatalogStore, namespace: str
) -> None:
    await store.abatch(
        [
            _doc(namespace, "send_email", "send an email"),
            _doc(namespace, "make_event", "create a calendar event"),
            _doc(namespace, "add_todo", "add a todo"),
        ]
    )

    hits = await store.asearch((namespace,), query="email", limit=3)

    assert [hit.key for hit in hits][0] == "send_email"
    assert hits[0].score == pytest.approx(1.0)
    assert present(hits[0].score) > present(hits[1].score)
    assert hits[0].value == {"description": "send an email"}
    assert hits[0].namespace == (namespace,)


async def test_a_search_never_leaves_its_namespace(store: CatalogStore, namespace: str) -> None:
    await store.abatch(
        [
            _doc(namespace, "send_email", "send an email"),
            _doc(f"{namespace}-other", "other_email", "send an email too"),
        ]
    )

    hits = await store.asearch((namespace,), query="email", limit=10)

    assert [hit.key for hit in hits] == ["send_email"]


async def test_one_batch_searches_each_namespace_from_one_embedding_of_the_query(
    store: CatalogStore,
    namespace: str,
    embedder: CatalogEmbedder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = f"{namespace}-other"
    await store.abatch(
        [
            _doc(namespace, "send_email", "send an email"),
            _doc(other, "other_email", "send an email too"),
        ]
    )
    queries = AsyncMock(wraps=embedder.embeddings.aembed_query)
    monkeypatch.setattr(embedder.embeddings, "aembed_query", queries)

    first, second = cast(
        list[list[SearchItem]],
        await store.abatch(
            [
                SearchOp((namespace,), None, 10, 0, "email"),
                SearchOp((other,), None, 10, 0, "email"),
            ]
        ),
    )

    assert [hit.key for hit in first] == ["send_email"]
    assert [hit.key for hit in second] == ["other_email"]
    queries.assert_awaited_once_with("email")


@pytest.mark.regression
async def test_one_retrieval_over_many_namespaces_holds_one_connection(
    store: CatalogStore, namespace: str, pg_engine: AsyncEngine
) -> None:
    # Prod 2026-12-16: one retrieve_tools over ~13 activated integrations took ~13 pool
    # connections at once (the pool is 10), so a few agent runs starved every request.
    namespaces = [f"{namespace}-{index}" for index in range(13)]
    await store.abatch([_doc(ns, "send_email", "send an email") for ns in namespaces])
    pool = pg_engine.sync_engine.pool
    held = peak = 0

    def checked_out(*_: object) -> None:
        nonlocal held, peak
        held += 1
        peak = max(peak, held)

    def checked_in(*_: object) -> None:
        nonlocal held
        held -= 1

    event.listen(pool, "checkout", checked_out)
    event.listen(pool, "checkin", checked_in)
    try:
        results = cast(
            list[list[SearchItem]],
            await store.abatch([SearchOp((ns,), None, 5, 0, "email") for ns in namespaces]),
        )
    finally:
        event.remove(pool, "checkout", checked_out)
        event.remove(pool, "checkin", checked_in)

    assert peak == 1
    assert [[(hit.namespace, hit.key) for hit in hits] for hits in results] == [
        [((ns,), "send_email")] for ns in namespaces
    ]


async def test_limit_and_offset_page_the_ranking(store: CatalogStore, namespace: str) -> None:
    await store.abatch(
        [
            _doc(namespace, "a", "email email email"),
            _doc(namespace, "b", "email email"),
            _doc(namespace, "c", "email todo todo"),
        ]
    )

    first = await store.asearch((namespace,), query="email", limit=1, offset=0)
    second = await store.asearch((namespace,), query="email", limit=1, offset=1)

    assert [hit.key for hit in first] != [hit.key for hit in second]
    assert len(first) == len(second) == 1


async def test_a_put_overwrites_the_document_under_its_key(
    store: CatalogStore, namespace: str, pg_engine: AsyncEngine
) -> None:
    await store.abatch([_doc(namespace, "send", "send an email")])
    await store.abatch([_doc(namespace, "send", "check the weather")])

    item = await store.aget((namespace,), "send")

    assert item is not None
    assert item.value == {"description": "check the weather"}
    assert await _row_count(pg_engine, namespace) == 1


async def test_a_delete_removes_the_document(store: CatalogStore, namespace: str) -> None:
    await store.abatch([_doc(namespace, "send", "send an email")])

    await store.adelete((namespace,), "send")

    assert await store.abatch([GetOp((namespace,), "send")]) == [None]


async def test_syncing_an_unchanged_catalog_embeds_nothing(
    store: CatalogStore, namespace: str, embed_batch_calls: AsyncMock
) -> None:
    docs = [_doc(namespace, "send", "send an email"), _doc(namespace, "make", "calendar event")]
    await store.sync(docs, namespaces=[namespace])
    embed_batch_calls.reset_mock()

    result = await store.sync(docs, namespaces=[namespace])

    assert (result.upserted, result.deleted) == (0, 0)
    embed_batch_calls.assert_not_awaited()


async def test_a_sync_embeds_only_what_changed_and_removes_what_is_gone(
    store: CatalogStore, namespace: str, embed_batch_calls: AsyncMock, pg_engine: AsyncEngine
) -> None:
    await store.sync(
        [
            _doc(namespace, "keep", "send an email"),
            _doc(namespace, "edit", "old todo"),
            _doc(namespace, "gone", "weather"),
        ],
        namespaces=[namespace],
    )
    embed_batch_calls.reset_mock()

    result = await store.sync(
        [
            _doc(namespace, "keep", "send an email"),
            _doc(namespace, "edit", "new calendar text"),
            _doc(namespace, "added", "another todo"),
        ],
        namespaces=[namespace],
    )

    assert (result.upserted, result.deleted) == (2, 1)
    embedded = [text for call in embed_batch_calls.await_args_list for text in call.args[0]]
    assert sorted(embedded) == ["another todo", "new calendar text"]
    assert await _row_count(pg_engine, namespace) == 3
    assert await store.aget((namespace,), "gone") is None


async def test_a_document_another_owner_manages_survives_a_sync(
    store: CatalogStore, namespace: str
) -> None:
    await store.abatch([_doc(namespace, "custom", "a custom pointer")])

    await store.sync([], namespaces=[namespace], keep=lambda doc: doc == (namespace, "custom"))

    assert await store.aget((namespace,), "custom") is not None


async def test_deleting_a_namespace_removes_its_documents_under_every_model(
    store: CatalogStore,
    namespace: str,
    monkeypatch: pytest.MonkeyPatch,
    pg_engine: AsyncEngine,
) -> None:
    await store.abatch([_doc(namespace, "send", "send an email")])
    monkeypatch.setattr(catalog_store, "catalog_embedder", _embedder_of("test-other-model"))
    await store.abatch([_doc(namespace, "send", "send an email")])
    assert await _row_count(pg_engine, namespace) == 2

    deleted = await store.delete_namespace(namespace)

    assert deleted == 2
    assert await _row_count(pg_engine, namespace) == 0


async def test_a_model_change_fills_in_beside_the_old_vectors(
    store: CatalogStore, namespace: str, monkeypatch: pytest.MonkeyPatch, pg_engine: AsyncEngine
) -> None:
    docs = [_doc(namespace, "send", "send an email")]
    await store.sync(docs, namespaces=[namespace])
    monkeypatch.setattr(catalog_store, "catalog_embedder", _embedder_of("test-other-model"))

    assert await store.asearch((namespace,), query="email") == []
    result = await store.sync(docs, namespaces=[namespace])

    assert result.upserted == 1
    assert await _row_count(pg_engine, namespace) == 2
    assert [hit.key for hit in await store.asearch((namespace,), query="email")] == ["send"]


async def test_a_search_without_a_matching_namespace_returns_nothing(store: CatalogStore) -> None:
    assert await store.abatch([SearchOp(("no-such-namespace",), None, 5, 0, "email")]) == [[]]
