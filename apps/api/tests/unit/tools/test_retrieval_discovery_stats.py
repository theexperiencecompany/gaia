"""retrieve_tools discovery mode: search failures, the hit counts it reports, and what it searches."""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from langgraph.store.base import SearchItem, SearchOp
import pytest

from app.agents.tools.core import retrieval
from app.constants.log_tags import LogTag
from app.db.vector import catalog_store
from app.db.vector.catalog_store import CatalogEmbedder, CatalogStore
from app.models.integration_models import PublicIntegrationSearchHit
from app.override.langgraph_bigtool.utils import RetrieveToolsResult
from tests._harness.pg_session import new_session, patched_session, rows
from tests.helpers import search_store


def _item(key: str, namespace: tuple[str, ...]) -> SearchItem:
    now = datetime.now(UTC)
    return SearchItem(
        namespace=namespace, key=key, value={}, created_at=now, updated_at=now, score=0.5
    )


class TestEverySearchFailed:
    def test_a_partial_outage_is_logged_per_failure_and_degrades(self) -> None:
        with patch.object(retrieval, "log") as mock_log:
            retrieval._raise_if_every_search_failed([ValueError("chroma down"), []])

        mock_log.error.assert_called_once_with(
            f"{LogTag.TOOL} retrieve_tools search task failed",
            error="chroma down",
            error_type="ValueError",
        )

    def test_a_total_outage_raises_the_first_failure(self) -> None:
        first, second = ValueError("one"), RuntimeError("two")

        with patch.object(retrieval, "log"), pytest.raises(ValueError) as raised:
            retrieval._raise_if_every_search_failed([first, second])

        assert raised.value is first


class TestSearchHitStats:
    def test_hits_are_counted_per_source_and_per_namespace(self) -> None:
        linear_and_jira = [
            PublicIntegrationSearchHit(integration_id="linear", name="Linear", relevance_score=0.9),
            PublicIntegrationSearchHit(integration_id="jira", name="Jira", relevance_score=0.8),
        ]
        asana = [
            PublicIntegrationSearchHit(integration_id="asana", name="Asana", relevance_score=0.7)
        ]
        stats = retrieval._search_hit_stats(
            [
                [],
                linear_and_jira,
                [_item("GMAIL_SEND_EMAIL", ("gmail",)), _item("x", ("users", "u1"))],
                RuntimeError("search failed"),
                asana,
                [_item("create_todo", ())],
            ]
        )

        assert stats.chroma_hits == 3
        assert stats.public_hits == 3
        assert stats.per_namespace_hits == {"gmail": 1, "users::u1": 1, "default": 1}

    def test_the_preview_stops_at_ten_hits_across_results(self) -> None:
        first = [_item(f"a{i}", ("general",)) for i in range(12)]
        second = [_item("b0", ("gmail",))]

        stats = retrieval._search_hit_stats([first, second])

        assert stats.chroma_preview == [f"('general',)::a{i}" for i in range(10)]

    def test_a_short_first_result_lets_the_preview_continue_into_the_next(self) -> None:
        first = [_item(f"a{i}", ("general",)) for i in range(9)]
        second = [_item("b0", ("gmail",)), _item("b1", ("gmail",))]

        stats = retrieval._search_hit_stats([first, second])

        assert stats.chroma_preview[-1] == "('gmail',)::b0"
        assert len(stats.chroma_preview) == 10


async def _discover(
    hits: list[SearchItem], mcp_names_for: dict[str, set[str]]
) -> tuple[RetrieveToolsResult, MagicMock, MagicMock | AsyncMock]:
    store = search_store(lambda _op: hits)
    registry = MagicMock()
    registry.get_tool_names.return_value = []
    registry.get_category_of_tool.return_value = None

    async def _mcp_names(
        user_id: str | None, _active_targets: Mapping[str, object] | None = None
    ) -> retrieval._UserMcpTools:
        return retrieval._UserMcpTools(mcp_names_for.get(user_id or "", set()), {})

    with (
        patch.object(retrieval, "get_tool_registry", new=AsyncMock(return_value=registry)),
        patch.object(retrieval, "_get_user_context", new=AsyncMock(return_value=({"notion"}, {}))),
        patch.object(retrieval, "_user_mcp_tools", new=AsyncMock(side_effect=_mcp_names)),
        patch.object(retrieval, "get_active", new=AsyncMock(return_value=set())),
        patch.object(retrieval, "log") as mock_log,
    ):
        fn = retrieval.get_retrieve_tools_function(
            tool_space="notion", include_subagents=False, limit=3
        )
        result = await fn(
            store=store,
            config={"configurable": {"user_id": "u1"}},
            query="search my pages",
            exact_tool_names=[],
        )
    return result, store, mock_log


class TestDiscovery:
    async def test_the_query_and_limit_reach_the_search_and_the_users_mcp_tools_survive(
        self,
    ) -> None:
        result, store, _ = await _discover(
            [_item("notion-search", ("notion",))], {"u1": {"notion-search"}}
        )

        store.abatch.assert_awaited_once_with(
            [
                SearchOp(("notion",), None, 3, 0, "search my pages"),
                SearchOp(("general",), None, 5, 0, "search my pages"),
            ]
        )
        assert result["response"] == ["notion-search"]

    async def test_an_empty_index_warns_the_operator(self) -> None:
        _, _, mock_log = await _discover([], {})

        mock_log.warning.assert_called_once_with(
            f"{LogTag.TOOL} retrieve_tools: 0 catalog hits — check that index_tools_to_store "
            "actually wrote docs for this namespace",
            tool_space="notion",
            user_id="u1",
        )


class TestOneEmbeddingPerRetrieval:
    async def test_a_retrieval_over_several_namespaces_embeds_its_query_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The tool space and the always-searched general space are two namespaces and one query."""
        embeddings = MagicMock()
        embeddings.aembed_query = AsyncMock(return_value=[0.5])
        embedder = CatalogEmbedder("test-model", embeddings)
        monkeypatch.setattr(catalog_store, "catalog_embedder", AsyncMock(return_value=embedder))
        registry = MagicMock()
        registry.get_tool_names.return_value = []
        with (
            patch.object(retrieval, "get_tool_registry", new=AsyncMock(return_value=registry)),
            patch.object(
                retrieval,
                "_get_user_context",
                new=AsyncMock(return_value=({"gmail", "general"}, {})),
            ),
            patch.object(
                retrieval,
                "_user_mcp_tools",
                new=AsyncMock(return_value=retrieval._UserMcpTools(set(), {})),
            ),
            patch.object(retrieval, "get_active", new=AsyncMock(return_value=set())),
            patched_session(
                "app.db.vector.catalog_store.get_db_session", new_session(rows(), rows())
            ),
        ):
            fn = retrieval.get_retrieve_tools_function(
                tool_space="gmail", include_subagents=False, limit=3
            )
            await fn(
                store=CatalogStore(),
                config={"configurable": {"user_id": "u1"}},
                query="send mail",
                exact_tool_names=[],
            )

        embeddings.aembed_query.assert_awaited_once_with("send mail")


class TestRunSearches:
    async def test_the_store_searches_go_as_one_batch_ahead_of_the_public_search(self) -> None:
        store = search_store(lambda op: [_item("t", op.namespace_prefix)])
        ops = [
            SearchOp(("general",), None, 10, 0, "mail"),
            SearchOp(("subagents",), None, 15, 0, "mail"),
        ]
        public = [PublicIntegrationSearchHit(integration_id="x", relevance_score=0.1)]
        scope = retrieval._RetrievalScope(
            user_id="u1", tool_space="general", include_subagents=True
        )
        with patch.object(
            retrieval, "search_public_integrations", new=AsyncMock(return_value=public)
        ) as search_public:
            results = await retrieval._run_searches(store, ops, "mail", scope)

        store.abatch.assert_awaited_once_with(ops)
        search_public.assert_awaited_once_with(query="mail", limit=15)
        general, subagents, public_hits = results
        assert [hit.namespace for hit in cast(list[SearchItem], general)] == [("general",)]
        assert [hit.namespace for hit in cast(list[SearchItem], subagents)] == [("subagents",)]
        assert public_hits == public

    async def test_a_failed_batch_leaves_the_public_search_answering(self) -> None:
        store = search_store(lambda _op: [])
        store.abatch.side_effect = RuntimeError("db down")
        scope = retrieval._RetrievalScope(
            user_id="u1", tool_space="general", include_subagents=True
        )
        with patch.object(retrieval, "search_public_integrations", new=AsyncMock(return_value=[])):
            results = await retrieval._run_searches(store, [], "mail", scope)

        assert [type(r) for r in results] == [RuntimeError, list]


class TestDiscoveryReachesThePublicSearch:
    async def test_the_users_query_is_searched_in_the_public_integrations_too(self) -> None:
        registry = MagicMock()
        registry.get_tool_names.return_value = []
        user_context: tuple[set[str], dict[str, object]] = ({"general", "subagents"}, {})
        with (
            patch.object(retrieval, "get_tool_registry", new=AsyncMock(return_value=registry)),
            patch.object(retrieval, "_get_user_context", new=AsyncMock(return_value=user_context)),
            patch.object(
                retrieval,
                "_user_mcp_tools",
                new=AsyncMock(return_value=retrieval._UserMcpTools(set(), {})),
            ),
            patch.object(retrieval, "get_active", new=AsyncMock(return_value=set())),
            patch.object(
                retrieval, "search_public_integrations", new=AsyncMock(return_value=[])
            ) as search_public,
        ):
            fn = retrieval.get_retrieve_tools_function(include_subagents=True, limit=3)
            await fn(
                store=search_store(lambda _op: []),
                config={"configurable": {"user_id": "u1"}},
                query="open a pr",
                exact_tool_names=[],
            )

        search_public.assert_awaited_once_with(query="open a pr", limit=15)
