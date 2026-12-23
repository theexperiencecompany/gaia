"""CatalogStore: what it refuses, what its content hash covers, and which documents a sync touches."""

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
from typing import Literal, cast
from unittest.mock import AsyncMock, MagicMock

from langgraph.store.base import GetOp, ListNamespacesOp, Op, PutOp, SearchItem, SearchOp
import pytest
from sqlalchemy import CursorResult

from app.agents.tools.core.hosted_embeddings import HostedEmbeddings
from app.agents.tools.core.local_embeddings import FastEmbedEmbeddings
from app.agents.tools.core.store import RetryingGeminiEmbeddings
from app.constants.catalog import (
    CATALOG_EMBEDDINGS_PROVIDER,
    CATALOG_STORE_PROVIDER,
    CATALOG_WRITE_CHUNK_DOCS,
    GEMINI_EMBEDDING_MODEL,
)
from app.constants.memory import HOSTED_EMBEDDING_MODEL, LOCAL_EMBEDDING_MODEL
from app.core.lazy_loader import providers
from app.db.vector import catalog_store
from app.db.vector.catalog_store import (
    CatalogEmbedder,
    CatalogStore,
    _embedded_text,
    catalog_embedder,
    content_hash,
    get_catalog_store,
    namespace_of,
)
from tests._harness.pg_session import compiled, executed, new_session, patched_session, rows
from tests.helpers import captured_wide_event, last_await

_SESSION = "app.db.vector.catalog_store.get_db_session"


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
        with pytest.raises(ValueError, match="^a catalog search needs a query$"):
            await seams.store.abatch([SearchOp(("gmail",), None, 5, 0, None)])

    async def test_a_search_with_a_filter_is_refused(self, seams: _Seams) -> None:
        with pytest.raises(NotImplementedError, match="^the catalog does not filter on values$"):
            await seams.store.abatch([SearchOp(("gmail",), {"source": "mcp"}, 5, 0, "mail")])

    async def test_listing_namespaces_is_refused(self, seams: _Seams) -> None:
        with pytest.raises(NotImplementedError, match="^the catalog does not list namespaces$"):
            await seams.store.abatch(
                [ListNamespacesOp(match_conditions=None, max_depth=None, limit=1, offset=0)]
            )

    def test_sync_batch_is_refused(self, seams: _Seams) -> None:
        with pytest.raises(NotImplementedError, match="^CatalogStore is async only; use abatch$"):
            seams.store.batch([GetOp(("gmail",), "send")])


class TestPuts:
    async def test_the_last_put_of_a_key_wins(self, seams: _Seams) -> None:
        await seams.store.abatch([_doc("send", "first"), _doc("send", "second")])

        upserts = last_await(seams.apply).kwargs["upserts"]
        assert [op.value for op in upserts] == [{"description": "second"}]

    async def test_a_put_of_none_deletes_the_key(self, seams: _Seams) -> None:
        await seams.store.abatch([PutOp(namespace=("gmail",), key="send", value=None)])

        kwargs = last_await(seams.apply).kwargs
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
        assert last_await(seams.apply).kwargs["upserts"] == [changed, new]

    async def test_a_stored_document_gone_from_the_source_is_deleted(self, seams: _Seams) -> None:
        seams.stored_hashes.return_value = {("gmail", "gone"): "h"}

        result = await seams.store.sync([], namespaces=["gmail"])

        assert result.deleted == 1
        assert last_await(seams.apply).kwargs["deletes"] == [("gmail", "gone")]

    async def test_a_document_another_owner_manages_is_kept(self, seams: _Seams) -> None:
        seams.stored_hashes.return_value = {("subagents", "custom1"): "h"}

        result = await seams.store.sync(
            [], namespaces=["subagents"], keep=lambda doc: doc == ("subagents", "custom1")
        )

        assert result.deleted == 0

    async def test_a_document_without_text_to_embed_is_refused_when_written(self) -> None:
        with pytest.raises(
            ValueError, match=r"^catalog put \('gmail',\)/'send' has no text in \['description'\]$"
        ):
            _embedded_text(_doc("send", "   "))


class TestCatalogEmbedder:
    async def test_gemini_embeddings_key_rows_by_the_gemini_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        embeddings = MagicMock(spec=RetryingGeminiEmbeddings)
        monkeypatch.setattr(providers, "aget", AsyncMock(return_value=embeddings))

        embedder = await catalog_embedder()

        assert (embedder.model, embedder.embeddings) == (GEMINI_EMBEDDING_MODEL, embeddings)

    async def test_local_embeddings_key_rows_by_the_local_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        embeddings = MagicMock(spec=FastEmbedEmbeddings)
        monkeypatch.setattr(providers, "aget", AsyncMock(return_value=embeddings))

        assert (await catalog_embedder()).model == LOCAL_EMBEDDING_MODEL.name

    async def test_hosted_embeddings_key_rows_by_the_hosted_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        embeddings = HostedEmbeddings()
        monkeypatch.setattr(providers, "aget", AsyncMock(return_value=embeddings))

        assert (await catalog_embedder()).model == HOSTED_EMBEDDING_MODEL.name


class TestEmbeddedText:
    def test_the_index_fields_are_joined_with_a_space_in_order(self) -> None:
        op = PutOp(
            namespace=("gmail",),
            key="send",
            value={"description": "Send mail", "name": "send_email"},
            index=["description", "name"],
        )

        assert _embedded_text(op) == "Send mail send_email"

    @pytest.mark.parametrize("index", [None, False, []])
    def test_a_put_that_names_no_fields_to_embed_is_refused(
        self, index: Literal[False] | list[str] | None
    ) -> None:
        op = PutOp(namespace=("gmail",), key="send", value={"description": "x"}, index=index)

        with pytest.raises(
            ValueError,
            match=r"^catalog put \('gmail',\)/'send' must name the fields to embed$",
        ):
            _embedded_text(op)

    def test_a_put_with_no_value_is_refused_naming_the_document(self) -> None:
        op = PutOp(namespace=("gmail",), key="send", value=None, index=["description"])

        with pytest.raises(
            ValueError, match=r"^catalog put \('gmail',\)/'send' has no value to embed$"
        ):
            _embedded_text(op)

    def test_a_delete_that_returns_no_cursor_result_is_refused_naming_its_type(self) -> None:
        with pytest.raises(TypeError, match=r"^a catalog DELETE returns a CursorResult, got str$"):
            catalog_store._rowcount("not a result")


class TestContentHashValue:
    def test_the_hash_is_the_sha256_of_the_sorted_value_and_index(self) -> None:
        op = PutOp(
            namespace=("gmail",),
            key="send",
            value={"name": "n", "description": "d"},
            index=["description"],
        )
        payload = json.dumps(
            {"index": ["description"], "value": {"description": "d", "name": "n"}}, sort_keys=True
        )

        assert content_hash(op) == hashlib.sha256(payload.encode()).hexdigest()

    def test_the_order_of_a_values_keys_does_not_change_the_hash(self) -> None:
        first = PutOp(("gmail",), "k", {"a": 1, "b": 2}, index=["a"])
        second = PutOp(("gmail",), "k", {"b": 2, "a": 1}, index=["a"])

        assert content_hash(first) == content_hash(second)


@dataclass
class _Embedder:
    """The catalog embedder with its two embedding calls exposed for assertion."""

    query: AsyncMock
    documents: AsyncMock


@pytest.fixture
def embedder(monkeypatch: pytest.MonkeyPatch) -> _Embedder:
    embeddings = MagicMock()
    query = AsyncMock(return_value=[0.5])
    documents = AsyncMock(side_effect=lambda texts: [[1.0]] * len(texts))
    embeddings.aembed_query = query
    embeddings.aembed_documents = documents
    built = CatalogEmbedder("test-model", embeddings)
    monkeypatch.setattr(catalog_store, "catalog_embedder", AsyncMock(return_value=built))
    return _Embedder(query, documents)


class TestEmbedderLookup:
    async def test_the_catalog_embedder_comes_from_the_catalog_embeddings_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        aget = AsyncMock(return_value=MagicMock(spec=FastEmbedEmbeddings))
        monkeypatch.setattr(providers, "aget", aget)

        await catalog_embedder()

        aget.assert_awaited_once_with(CATALOG_EMBEDDINGS_PROVIDER)


class TestBatchRouting:
    async def test_each_op_answers_at_its_own_position(
        self, seams: _Seams, embedder: _Embedder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        got = object()
        get = AsyncMock(return_value=got)
        monkeypatch.setattr(seams.store, "_get", get)
        get_op = GetOp(("gmail",), "send")
        stamp = datetime(2026, 1, 1, tzinfo=UTC)
        session = new_session(rows((0, "send", {"d": 1}, stamp, stamp, 0.9)))

        with patched_session(_SESSION, session):
            results = await seams.store.abatch(
                [_doc("a", "x"), get_op, SearchOp(("gmail",), None, 5, 0, "mail")]
            )

        assert results[:2] == [None, got]
        assert [(i.namespace, i.key, i.score) for i in cast(list[SearchItem], results[2])] == [
            (("gmail",), "send", 0.9)
        ]
        get.assert_awaited_once_with(get_op)

    async def test_each_distinct_query_of_a_batch_is_embedded_once(
        self, seams: _Seams, embedder: _Embedder
    ) -> None:
        """One retrieval searches several namespaces for the same text: one embedding call, not one per namespace."""
        vectors = {"mail": [1.0], "files": [2.0]}
        embedder.query.side_effect = lambda text: vectors[text]
        session = new_session(rows())

        with patched_session(_SESSION, session):
            await seams.store.abatch(
                [
                    SearchOp(("gmail",), None, 5, 0, "mail"),
                    SearchOp(("general",), None, 5, 0, "mail"),
                    SearchOp(("drive",), None, 5, 0, "files"),
                ]
            )

        _, params = compiled(executed(session)[0])
        assert [c.args for c in embedder.query.await_args_list] == [("mail",), ("files",)]
        assert [v for k, v in sorted(params.items()) if k.startswith("embedding")] == [
            [1.0],
            [1.0],
            [2.0],
        ]

    async def test_an_unknown_op_is_refused_naming_its_type(self, seams: _Seams) -> None:
        with pytest.raises(ValueError, match="^Unknown operation type: <class 'str'>$"):
            await seams.store.abatch([cast(Op, "not an op")])


class TestGet:
    async def test_a_stored_document_is_read_under_the_catalog_model(
        self, embedder: _Embedder
    ) -> None:
        created, updated = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)
        result = MagicMock()
        result.one_or_none.return_value = ({"description": "d"}, created, updated)
        session = new_session(result)

        with patched_session(_SESSION, session):
            item = await CatalogStore()._get(GetOp(("gmail",), "send"))

        sql, params = compiled(executed(session)[0])
        assert sql == (
            "SELECT catalog_embeddings.value, catalog_embeddings.created_at, "
            "catalog_embeddings.updated_at FROM catalog_embeddings "
            "WHERE catalog_embeddings.model = %(model_1)s "
            "AND catalog_embeddings.namespace = %(namespace_1)s "
            "AND catalog_embeddings.key = %(key_1)s"
        )
        assert params == {"model_1": "test-model", "namespace_1": "gmail", "key_1": "send"}
        assert item is not None
        assert (item.namespace, item.key, item.value) == (("gmail",), "send", {"description": "d"})
        assert (item.created_at, item.updated_at) == (created, updated)

    async def test_a_missing_document_reads_as_none(self, embedder: _Embedder) -> None:
        result = MagicMock()
        result.one_or_none.return_value = None

        with patched_session(_SESSION, new_session(result)):
            assert await CatalogStore()._get(GetOp(("gmail",), "send")) is None


class TestSearch:
    async def test_every_search_of_a_batch_is_one_statement_ranked_within_its_namespace(
        self, embedder: _Embedder
    ) -> None:
        session = new_session(rows())

        with patched_session(_SESSION, session) as factory:
            await CatalogStore().abatch(
                [
                    SearchOp(("gmail",), None, 5, 2, "send mail"),
                    SearchOp(("general",), None, 3, 0, "send mail"),
                ]
            )

        factory.assert_called_once()
        sql, params = compiled(executed(session)[0])
        assert sql == (
            "SELECT anon_1.branch, anon_1.key, anon_1.value, anon_1.created_at, "
            "anon_1.updated_at, anon_1.score FROM ("
            "(SELECT %(param_1)s AS branch, catalog_embeddings.key AS key, "
            "catalog_embeddings.value AS value, catalog_embeddings.created_at AS created_at, "
            "catalog_embeddings.updated_at AS updated_at, "
            "%(param_2)s - (catalog_embeddings.embedding <=> %(embedding_1)s) AS score "
            "FROM catalog_embeddings WHERE catalog_embeddings.model = %(model_1)s "
            "AND catalog_embeddings.namespace = %(namespace_1)s "
            "ORDER BY score DESC LIMIT %(param_3)s OFFSET %(param_4)s)"
            " UNION ALL "
            "(SELECT %(param_5)s AS branch, catalog_embeddings.key AS key, "
            "catalog_embeddings.value AS value, catalog_embeddings.created_at AS created_at, "
            "catalog_embeddings.updated_at AS updated_at, "
            "%(param_6)s - (catalog_embeddings.embedding <=> %(embedding_2)s) AS score "
            "FROM catalog_embeddings WHERE catalog_embeddings.model = %(model_2)s "
            "AND catalog_embeddings.namespace = %(namespace_2)s "
            "ORDER BY score DESC LIMIT %(param_7)s OFFSET %(param_8)s)"
            ") AS anon_1 ORDER BY anon_1.branch, anon_1.score DESC"
        )
        assert params == {
            "param_1": 0,
            "param_2": 1,
            "embedding_1": [0.5],
            "model_1": "test-model",
            "namespace_1": "gmail",
            "param_3": 5,
            "param_4": 2,
            "param_5": 1,
            "param_6": 1,
            "embedding_2": [0.5],
            "model_2": "test-model",
            "namespace_2": "general",
            "param_7": 3,
            "param_8": 0,
        }

    async def test_rows_go_back_to_their_own_search_in_rank_order(
        self, embedder: _Embedder
    ) -> None:
        created, updated = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)
        session = new_session(
            rows(
                (0, "send", {"description": "d"}, created, updated, 0.75),
                (0, "draft", {"description": "e"}, created, updated, 0.5),
                (2, "post", {"description": "f"}, created, updated, 0.25),
            )
        )

        async with captured_wide_event() as event:
            with patched_session(_SESSION, session):
                gmail, general, slack = await CatalogStore().abatch(
                    [
                        SearchOp(("gmail",), None, 5, 0, "mail"),
                        SearchOp(("general",), None, 5, 0, "mail"),
                        SearchOp(("slack",), None, 5, 0, "mail"),
                    ]
                )

        assert [(i.namespace, i.key, i.score) for i in cast(list[SearchItem], gmail)] == [
            (("gmail",), "send", 0.75),
            (("gmail",), "draft", 0.5),
        ]
        assert general == []
        (post,) = cast(list[SearchItem], slack)
        assert (post.namespace, post.value, post.created_at, post.updated_at) == (
            ("slack",),
            {"description": "f"},
            created,
            updated,
        )
        assert event["vector"]["result_count"] == 3


class TestStoredHashes:
    async def test_no_namespaces_read_nothing(self, embedder: _Embedder) -> None:
        session = new_session()

        with patched_session(_SESSION, session) as factory:
            assert await CatalogStore().stored_hashes([]) == {}

        factory.assert_not_called()

    async def test_the_hash_of_each_stored_document_is_read_under_the_catalog_model(
        self, embedder: _Embedder
    ) -> None:
        session = new_session(rows(("gmail", "send", "h1"), ("slack", "post", "h2")))

        with patched_session(_SESSION, session):
            hashes = await CatalogStore().stored_hashes(["gmail", "slack"])

        sql, params = compiled(executed(session)[0])
        assert sql == (
            "SELECT catalog_embeddings.namespace, catalog_embeddings.key, "
            "catalog_embeddings.content_hash FROM catalog_embeddings "
            "WHERE catalog_embeddings.model = %(model_1)s "
            "AND catalog_embeddings.namespace IN (__[POSTCOMPILE_namespace_1])"
        )
        assert params == {"model_1": "test-model", "namespace_1": ["gmail", "slack"]}
        assert hashes == {("gmail", "send"): "h1", ("slack", "post"): "h2"}


class TestSyncReadsTheNamespaces:
    async def test_the_stored_hashes_are_read_for_the_namespaces_asked_about(
        self, seams: _Seams
    ) -> None:
        await seams.store.sync([], namespaces=["gmail", "slack"])

        seams.stored_hashes.assert_awaited_once_with(["gmail", "slack"])


class TestDeleteNamespace:
    async def test_every_row_of_the_namespace_goes_under_every_model(self) -> None:
        result = MagicMock(spec=CursorResult)
        result.rowcount = 4
        session = new_session(result)

        with patched_session(_SESSION, session):
            deleted = await CatalogStore().delete_namespace("gmail")

        sql, params = compiled(executed(session)[0])
        assert sql == (
            "DELETE FROM catalog_embeddings WHERE catalog_embeddings.namespace = %(namespace_1)s"
        )
        assert params == {"namespace_1": "gmail"}
        assert deleted == 4
        session.commit.assert_awaited_once()


class TestApply:
    async def test_deletes_go_under_every_model_before_anything_is_embedded(
        self, embedder: _Embedder
    ) -> None:
        session = new_session(MagicMock())

        with patched_session(_SESSION, session):
            await CatalogStore()._apply(upserts=[], deletes=[("gmail", "old"), ("slack", "gone")])

        sql, params = compiled(executed(session)[0])
        assert sql == (
            "DELETE FROM catalog_embeddings WHERE "
            "(catalog_embeddings.namespace, catalog_embeddings.key) "
            "IN (__[POSTCOMPILE_param_1])"
        )
        assert params == {"param_1": [("gmail", "old"), ("slack", "gone")]}
        session.commit.assert_awaited_once()

    async def test_nothing_to_delete_opens_no_session(self, embedder: _Embedder) -> None:
        session = new_session()

        with patched_session(_SESSION, session) as factory:
            await CatalogStore()._apply(upserts=[], deletes=[])

        factory.assert_not_called()

    async def test_each_put_is_embedded_from_its_text_and_stored_with_its_hash(
        self, embedder: _Embedder
    ) -> None:
        op = _doc("send", "Send mail")
        session = new_session(MagicMock())

        with patched_session(_SESSION, session):
            await CatalogStore()._apply(upserts=[op], deletes=[])

        embedder.documents.assert_awaited_once_with(["Send mail"])
        sql, params = compiled(executed(session)[0])
        assert sql == (
            "INSERT INTO catalog_embeddings "
            "(namespace, key, model, value, content_hash, embedding) "
            "VALUES (%(namespace_m0)s, %(key_m0)s, %(model_m0)s, %(value_m0)s::JSONB, "
            "%(content_hash_m0)s, %(embedding_m0)s) "
            "ON CONFLICT (namespace, key, model) DO UPDATE SET value = excluded.value, "
            "content_hash = excluded.content_hash, embedding = excluded.embedding"
        )
        assert params == {
            "namespace_m0": "gmail",
            "key_m0": "send",
            "model_m0": "test-model",
            "value_m0": {"description": "Send mail"},
            "content_hash_m0": content_hash(op),
            "embedding_m0": [1.0],
        }
        session.commit.assert_awaited_once()

    async def test_puts_are_embedded_and_written_one_chunk_at_a_time(
        self, embedder: _Embedder
    ) -> None:
        ops = [_doc(f"k{i}", f"d{i}") for i in range(CATALOG_WRITE_CHUNK_DOCS + 1)]
        session = new_session(MagicMock(), MagicMock())

        with patched_session(_SESSION, session):
            await CatalogStore()._apply(upserts=ops, deletes=[])

        calls = embedder.documents.await_args_list
        assert [len(call.args[0]) for call in calls] == [CATALOG_WRITE_CHUNK_DOCS, 1]
        assert calls[1].args[0] == [f"d{CATALOG_WRITE_CHUNK_DOCS}"]
        assert len(executed(session)) == 2
        assert session.commit.await_count == 2

    async def test_an_embedder_returning_the_wrong_number_of_vectors_writes_nothing(
        self, embedder: _Embedder
    ) -> None:
        embedder.documents.side_effect = None
        embedder.documents.return_value = []
        session = new_session()

        with patched_session(_SESSION, session), pytest.raises(ValueError, match="zip"):
            await CatalogStore()._apply(upserts=[_doc("send", "Send mail")], deletes=[])

        session.commit.assert_not_awaited()


class TestGetCatalogStore:
    async def test_the_store_is_the_catalog_providers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        built = CatalogStore()
        aget = AsyncMock(return_value=built)
        monkeypatch.setattr(providers, "aget", aget)

        assert await get_catalog_store() is built
        aget.assert_awaited_once_with(CATALOG_STORE_PROVIDER)

    async def test_a_provider_that_failed_to_start_is_a_loud_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(providers, "aget", AsyncMock(return_value=None))

        with pytest.raises(RuntimeError, match="^Catalog store not available$"):
            await get_catalog_store()
