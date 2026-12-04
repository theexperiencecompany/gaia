"""CatalogStore: what it refuses, what its content hash covers, and which documents a sync touches."""

from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

from langgraph.store.base import GetOp, ListNamespacesOp, PutOp, SearchOp
import pytest

from app.agents.tools.core.local_embeddings import FastEmbedEmbeddings
from app.agents.tools.core.store import RetryingGeminiEmbeddings
from app.constants.catalog import GEMINI_EMBEDDING_MODEL
from app.constants.memory import LOCAL_EMBEDDING_MODEL
from app.db.vector import catalog_store
from app.db.vector.catalog_store import (
    CatalogStore,
    _embedded_text,
    catalog_embedder,
    content_hash,
    namespace_of,
)


def _doc(key: str, description: str, namespace: str = "gmail") -> PutOp:
    return PutOp(
        namespace=(namespace,), key=key, value={"description": description}, index=["description"]
    )


@dataclass
class _Seams:
    """A store whose reads and writes are recorded instead of sent to Postgres."""

    store: CatalogStore
    stored_hashes: AsyncMock
    apply: AsyncMock


@pytest.fixture
def seams(monkeypatch: pytest.MonkeyPatch) -> _Seams:
    store = CatalogStore()
    stored_hashes = AsyncMock(return_value={})
    apply = AsyncMock()
    monkeypatch.setattr(store, "stored_hashes", stored_hashes)
    monkeypatch.setattr(store, "_apply", apply)
    return _Seams(store, stored_hashes, apply)


class TestNamespace:
    def test_a_single_segment_is_the_namespace(self) -> None:
        assert namespace_of(("gmail",)) == "gmail"

    @pytest.mark.parametrize("namespace", [(), ("a", "b")])
    def test_anything_else_is_refused(self, namespace: tuple[str, ...]) -> None:
        with pytest.raises(ValueError, match="one segment"):
            namespace_of(namespace)


class TestContentHash:
    def test_the_same_document_hashes_the_same(self) -> None:
        assert content_hash(_doc("send", "Send mail")) == content_hash(_doc("send", "Send mail"))

    def test_a_changed_value_changes_the_hash(self) -> None:
        assert content_hash(_doc("send", "Send mail")) != content_hash(_doc("send", "Send email"))

    def test_the_fields_embedded_are_part_of_the_hash(self) -> None:
        other_field = PutOp(
            namespace=("gmail",),
            key="send",
            value={"description": "Send mail"},
            index=["name"],
        )
        assert content_hash(_doc("send", "Send mail")) != content_hash(other_field)


class TestUnsupportedOperations:
    async def test_a_search_without_a_query_is_refused(self, seams: _Seams) -> None:
        with pytest.raises(ValueError, match="needs a query"):
            await seams.store.abatch([SearchOp(("gmail",), None, 5, 0, None)])

    async def test_a_search_with_a_filter_is_refused(self, seams: _Seams) -> None:
        with pytest.raises(NotImplementedError, match="filter"):
            await seams.store.abatch([SearchOp(("gmail",), {"source": "mcp"}, 5, 0, "mail")])

    async def test_listing_namespaces_is_refused(self, seams: _Seams) -> None:
        with pytest.raises(NotImplementedError, match="namespaces"):
            await seams.store.abatch(
                [ListNamespacesOp(match_conditions=None, max_depth=None, limit=1, offset=0)]
            )

    def test_sync_batch_is_refused(self, seams: _Seams) -> None:
        with pytest.raises(NotImplementedError, match="async only"):
            seams.store.batch([GetOp(("gmail",), "send")])


class TestPuts:
    async def test_the_last_put_of_a_key_wins(self, seams: _Seams) -> None:
        await seams.store.abatch([_doc("send", "first"), _doc("send", "second")])

        upserts = seams.apply.await_args.kwargs["upserts"]
        assert [op.value for op in upserts] == [{"description": "second"}]

    async def test_a_put_of_none_deletes_the_key(self, seams: _Seams) -> None:
        await seams.store.abatch([PutOp(namespace=("gmail",), key="send", value=None)])

        kwargs = seams.apply.await_args.kwargs
        assert kwargs["deletes"] == [("gmail", "send")]
        assert kwargs["upserts"] == []


class TestSync:
    async def test_an_unchanged_document_is_not_written(self, seams: _Seams) -> None:
        doc = _doc("send", "Send mail")
        seams.stored_hashes.return_value = {("gmail", "send"): content_hash(doc)}

        result = await seams.store.sync([doc], namespaces=["gmail"])

        assert (result.upserted, result.deleted) == (0, 0)
        seams.apply.assert_awaited_once_with(upserts=[], deletes=[])

    async def test_a_new_and_a_changed_document_are_written(self, seams: _Seams) -> None:
        stale = _doc("send", "old text")
        seams.stored_hashes.return_value = {("gmail", "send"): content_hash(stale)}
        changed, new = _doc("send", "Send mail"), _doc("draft", "Draft mail")

        result = await seams.store.sync([changed, new], namespaces=["gmail"])

        assert result.upserted == 2
        assert seams.apply.await_args.kwargs["upserts"] == [changed, new]

    async def test_a_stored_document_gone_from_the_source_is_deleted(self, seams: _Seams) -> None:
        seams.stored_hashes.return_value = {("gmail", "gone"): "h"}

        result = await seams.store.sync([], namespaces=["gmail"])

        assert result.deleted == 1
        assert seams.apply.await_args.kwargs["deletes"] == [("gmail", "gone")]

    async def test_a_document_another_owner_manages_is_kept(self, seams: _Seams) -> None:
        seams.stored_hashes.return_value = {("subagents", "custom1"): "h"}

        result = await seams.store.sync(
            [], namespaces=["subagents"], keep=lambda doc: doc == ("subagents", "custom1")
        )

        assert result.deleted == 0

    async def test_a_document_without_text_to_embed_is_refused_when_written(self) -> None:
        with pytest.raises(ValueError, match="no text"):
            _embedded_text(_doc("send", "   "))


class TestCatalogEmbedder:
    async def test_gemini_embeddings_key_rows_by_the_gemini_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        embeddings = MagicMock(spec=RetryingGeminiEmbeddings)
        monkeypatch.setattr(catalog_store.providers, "aget", AsyncMock(return_value=embeddings))

        embedder = await catalog_embedder()

        assert (embedder.model, embedder.embeddings) == (GEMINI_EMBEDDING_MODEL, embeddings)

    async def test_local_embeddings_key_rows_by_the_local_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        embeddings = MagicMock(spec=FastEmbedEmbeddings)
        monkeypatch.setattr(catalog_store.providers, "aget", AsyncMock(return_value=embeddings))

        assert (await catalog_embedder()).model == LOCAL_EMBEDDING_MODEL.name
