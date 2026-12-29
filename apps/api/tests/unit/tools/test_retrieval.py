"""Tests for app/agents/tools/core/retrieval.py — tool retrieval functions."""

from collections.abc import Sequence
from datetime import UTC, datetime
import json
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import BaseTool, StructuredTool
from langgraph.store.base import SearchItem, SearchOp
import pytest

from app.agents.core.subagents.integration_target import CustomMcpSubagent
from app.agents.core.subagents.registry import get_subagent_by_id
from app.agents.tools.core import retrieval
from app.agents.tools.core.retrieval import ScoredToolHit
from app.constants.catalog import SUBAGENTS_NAMESPACE
from app.models.integration_models import PublicIntegrationSearchHit, UserToolNamespaces
from app.models.mcp_config import MCPConfig
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.mcp import tool_naming
from app.services.mcp.tool_naming import stamp_tool_metadata
from app.utils.log_identifiers import user_text_shape
from tests.helpers import captured_wide_event, last_await, search_store, unchecked


def _make_subagent_mock(
    subagent_id: str, managed_by: str = "internal", name: str | None = None
) -> MagicMock:
    """Build a Subagent-shaped MagicMock for retrieval tests."""
    sa = MagicMock()
    sa.id = subagent_id
    sa.name = name or subagent_id.title()
    sa.managed_by = managed_by
    return sa


# ---------------------------------------------------------------------------
# _get_user_context
# ---------------------------------------------------------------------------


class TestGetUserContext:
    @pytest.mark.asyncio
    async def test_no_user_id_returns_defaults(self):
        from app.agents.tools.core.retrieval import _get_user_context

        ns, connected = await _get_user_context(None, "general", include_subagents=True)
        assert "general" in ns
        assert connected == {}

    @pytest.mark.asyncio
    async def test_with_user_id_gets_namespaces(self):
        from app.agents.tools.core.retrieval import _get_user_context

        with (
            patch(
                "app.agents.tools.core.retrieval.get_user_available_tool_namespaces",
                new_callable=AsyncMock,
                return_value=UserToolNamespaces(namespaces={"general", "gmail", "subagents"}),
            ),
            patch(
                "app.agents.tools.core.retrieval._resolve_connected_subagents",
                new_callable=AsyncMock,
                # gmail is not a platform subagent → custom integration in connected map
                return_value={"gmail": None},
            ),
        ):
            ns, connected = await _get_user_context("user1", "general", include_subagents=True)
        assert "general" in ns
        assert "gmail" in ns
        # gmail is not a platform integration -> treated as custom -> connected
        assert "gmail" in connected

    @pytest.mark.asyncio
    async def test_the_users_namespaces_are_added_to_the_seeds_for_that_user(self):
        from app.agents.tools.core.retrieval import _get_user_context

        namespaces = AsyncMock(return_value=UserToolNamespaces(namespaces={"gmail"}))
        with patch(
            "app.agents.tools.core.retrieval.get_user_available_tool_namespaces", namespaces
        ):
            ns, _ = await _get_user_context("user1", "general", include_subagents=False)

        namespaces.assert_awaited_once_with("user1")
        assert ns == {"general", "gmail"}

    @pytest.mark.asyncio
    async def test_user_context_exception_returns_defaults(self):
        from app.agents.tools.core.retrieval import _get_user_context

        with (
            patch(
                "app.agents.tools.core.retrieval.get_user_available_tool_namespaces",
                new_callable=AsyncMock,
                side_effect=RuntimeError("db fail"),
            ),
        ):
            async with captured_wide_event() as event:
                ns, connected = await _get_user_context("user1", "myspace", include_subagents=True)
        (warning,) = event["warnings"]
        assert warning["msg"].endswith("Failed to get user namespaces")
        assert warning["error_type"] == "RuntimeError"
        # Falls back to seeded defaults — non-platform tool spaces are NOT seeded
        assert "general" in ns
        assert "myspace" not in ns

    @pytest.mark.asyncio
    async def test_connected_integrations_with_subagent_config(self):
        from app.agents.tools.core.retrieval import _get_user_context

        slack_subagent = _make_subagent_mock("slack", "composio")

        with (
            patch(
                "app.agents.tools.core.retrieval.get_user_available_tool_namespaces",
                new_callable=AsyncMock,
                return_value=UserToolNamespaces(namespaces={"general", "slack", "subagents"}),
            ),
            patch(
                "app.agents.tools.core.retrieval._resolve_connected_subagents",
                new_callable=AsyncMock,
                return_value={"slack": slack_subagent.name},
            ),
        ):
            ns, connected = await _get_user_context("user1", "general", include_subagents=True)
        assert "slack" in connected


# ---------------------------------------------------------------------------
# _build_search_ops
# ---------------------------------------------------------------------------


def _namespaces_and_limits(ops: list[SearchOp]) -> list[tuple[tuple[str, ...], int | None]]:
    return [(op.namespace_prefix, op.limit) for op in ops]


class TestBuildSearchOps:
    def test_tool_space_in_namespaces(self):
        from app.agents.tools.core.retrieval import _build_search_ops, _RetrievalScope

        ops = _build_search_ops(
            "email",
            _RetrievalScope(user_id="u1", tool_space="gmail", include_subagents=False),
            {"gmail", "general"},
            limit=10,
        )
        # gmail search + general search (limited)
        assert _namespaces_and_limits(ops) == [(("gmail",), 10), (("general",), 5)]
        assert {op.query for op in ops} == {"email"}

    def test_general_space_no_duplicate(self):
        from app.agents.tools.core.retrieval import _build_search_ops, _RetrievalScope

        ops = _build_search_ops(
            "email",
            _RetrievalScope(user_id="u1", tool_space="general", include_subagents=False),
            {"general"},
            limit=10,
        )
        # Only one search for general (tool_space == general, skip second general search)
        assert _namespaces_and_limits(ops) == [(("general",), 10)]

    def test_no_subagent_searches_when_disabled(self):
        from app.agents.tools.core.retrieval import _build_search_ops, _RetrievalScope

        ops = _build_search_ops(
            "email",
            _RetrievalScope(user_id="u1", tool_space="general", include_subagents=False),
            {"general"},
            limit=10,
        )
        # Only the general search — scoped agents never look for subagents.
        assert _namespaces_and_limits(ops) == [(("general",), 10)]

    def test_subagent_search_when_enabled(self):
        from app.agents.tools.core.retrieval import _build_search_ops, _RetrievalScope

        ops = _build_search_ops(
            "email",
            _RetrievalScope(user_id="u1", tool_space="general", include_subagents=True),
            {"general"},
            limit=10,
        )
        # general + subagents namespace (MCP pointers); public integrations are not a store search
        assert ops == [
            SearchOp(("general",), None, 10, 0, "email"),
            SearchOp((SUBAGENTS_NAMESPACE,), None, 15, 0, "email"),
        ]

    def test_tool_space_not_in_namespaces(self):
        from app.agents.tools.core.retrieval import _build_search_ops, _RetrievalScope

        ops = _build_search_ops(
            "email",
            _RetrievalScope(user_id="u1", tool_space="slack", include_subagents=False),
            {"general"},
            limit=10,
        )
        # Only general search (slack not in namespaces)
        assert _namespaces_and_limits(ops) == [(("general",), 5)]


# ---------------------------------------------------------------------------
# _process_catalog_search_result
# ---------------------------------------------------------------------------


class TestProcessCatalogSearchResult:
    def _make_item(self, key: str, score: float = 0.8, namespace=None, value=None):
        item = MagicMock()
        item.key = key
        item.score = score
        item.namespace = namespace
        if value is not None:
            item.value = value
        return item

    def test_regular_tool_in_available(self):
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        item = self._make_item("GMAIL_SEND", namespace=("gmail",))
        registry = MagicMock()
        registry.get_category_of_tool.return_value = None

        result = _process_catalog_search_result(
            [item],
            {"GMAIL_SEND"},
            registry,
            retrieval._HitFilter(include_subagents=True),
        )
        assert len(result) == 1
        assert result[0]["id"] == "GMAIL_SEND"

    def test_regular_tool_not_in_available(self):
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        item = self._make_item("UNKNOWN_TOOL", namespace=("gmail",))
        registry = MagicMock()
        registry.get_category_of_tool.return_value = None

        result = _process_catalog_search_result(
            [item],
            {"GMAIL_SEND"},
            registry,
            retrieval._HitFilter(include_subagents=True),
        )
        assert len(result) == 0

    def test_general_namespace_filters_non_webpage_tools_for_subagent(self):
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        # tool_space != "general" -> general namespace should filter non-webpage tools
        item = self._make_item("create_todo", namespace=("general",))
        registry = MagicMock()
        registry.get_category_of_tool.return_value = None

        result = _process_catalog_search_result(
            [item],
            {"create_todo"},
            registry,
            retrieval._HitFilter(include_subagents=False, tool_space="gmail"),
        )
        assert len(result) == 0

    def test_general_namespace_allows_webpage_tools(self):
        from app.agents.tools.core.retrieval import (
            WEBPAGE_TOOLS,
            _process_catalog_search_result,
        )

        webpage_tool = WEBPAGE_TOOLS[0]
        item = self._make_item(webpage_tool, namespace=("general",))
        registry = MagicMock()
        registry.get_category_of_tool.return_value = None

        result = _process_catalog_search_result(
            [item],
            {webpage_tool},
            registry,
            retrieval._HitFilter(include_subagents=False, tool_space="gmail"),
        )
        assert len(result) == 1

    def test_delegated_tools_filtered_when_subagents_included(self):
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        item = self._make_item("GMAIL_SEND", namespace=("gmail",))
        registry = MagicMock()
        registry.get_category_of_tool.return_value = "email_category"
        category = MagicMock()
        category.is_delegated = True
        registry.get_category.return_value = category

        result = _process_catalog_search_result(
            [item],
            {"GMAIL_SEND"},
            registry,
            retrieval._HitFilter(include_subagents=True),
        )
        assert len(result) == 0


# ---------------------------------------------------------------------------
# _process_search_results
# ---------------------------------------------------------------------------


class TestProcessSearchResults:
    @pytest.mark.asyncio
    async def test_handles_exceptions_in_results(self):
        from app.agents.tools.core.retrieval import _process_search_results

        registry = MagicMock()
        results: list[list[SearchItem] | list[PublicIntegrationSearchHit] | BaseException] = [
            RuntimeError("search fail"),
            [],
        ]
        processed = _process_search_results(
            results,
            set(),
            registry,
            retrieval._HitFilter(include_subagents=False),
        )
        assert processed == []

    @pytest.mark.asyncio
    async def test_handles_empty_results(self):
        from app.agents.tools.core.retrieval import _process_search_results

        registry = MagicMock()
        empty: list[list[SearchItem] | list[PublicIntegrationSearchHit] | BaseException] = [
            [],
            unchecked(None),  # a lane that answered nothing at all
        ]
        processed = _process_search_results(
            empty,
            set(),
            registry,
            retrieval._HitFilter(include_subagents=False),
        )
        assert processed == []

    @pytest.mark.asyncio
    async def test_public_integration_hits_render_as_integration_entries(self):
        from app.agents.tools.core.retrieval import _process_search_results

        registry = MagicMock()
        public_results = [
            PublicIntegrationSearchHit(integration_id="abc", name="App", relevance_score=0.9)
        ]
        processed = _process_search_results(
            [public_results],
            set(),
            registry,
            retrieval._HitFilter(include_subagents=True),
        )
        assert [r["id"] for r in processed] == ["integration:abc (App)"]


# ---------------------------------------------------------------------------
# _deduplicate_and_sort
# ---------------------------------------------------------------------------


class TestDeduplicateAndSort:
    def test_deduplicates(self):
        from app.agents.tools.core.retrieval import _deduplicate_and_sort

        results: list[ScoredToolHit] = [
            {"id": "a", "score": 0.9},
            {"id": "a", "score": 0.8},
            {"id": "b", "score": 0.7},
        ]
        out = _deduplicate_and_sort(results, 10)
        assert out == ["a", "b"]

    def test_respects_limit(self):
        from app.agents.tools.core.retrieval import _deduplicate_and_sort

        results: list[ScoredToolHit] = [
            {"id": "a", "score": 0.9},
            {"id": "b", "score": 0.8},
            {"id": "c", "score": 0.7},
        ]
        out = _deduplicate_and_sort(results, 2)
        assert len(out) == 2

    def test_sorts_by_score_descending(self):
        from app.agents.tools.core.retrieval import _deduplicate_and_sort

        results: list[ScoredToolHit] = [
            {"id": "c", "score": 0.3},
            {"id": "a", "score": 0.9},
            {"id": "b", "score": 0.6},
        ]
        out = _deduplicate_and_sort(results, 10)
        assert out == ["a", "b", "c"]

    def test_handles_none_score(self):
        from app.agents.tools.core.retrieval import _deduplicate_and_sort

        results: list[ScoredToolHit] = [
            {"id": "a", "score": None},
            {"id": "b", "score": 0.5},
        ]
        out = _deduplicate_and_sort(results, 10)
        assert out == ["b", "a"]


# get_retrieve_tools_function / retrieve_tools
# ---------------------------------------------------------------------------


class TestGetRetrieveToolsFunction:
    def test_returns_callable(self):
        from app.agents.tools.core.retrieval import get_retrieve_tools_function

        fn = get_retrieve_tools_function()
        assert callable(fn)

    def test_docstring_has_no_subagent_section(self):
        from app.agents.tools.core.retrieval import get_retrieve_tools_function

        for fn in (
            get_retrieve_tools_function(),
            get_retrieve_tools_function(include_subagents=False),
        ):
            assert fn.__doc__ == retrieval._RETRIEVE_TOOLS_BASE_DOC
            assert "SUBAGENT TOOLS" not in (fn.__doc__ or "")
            assert "subagent:" not in (fn.__doc__ or "")
            assert "handoff" not in (fn.__doc__ or "")


class TestRetrieveToolsBinding:
    @pytest.mark.asyncio
    async def test_binding_mode_stamps_the_wide_event(self):
        """The binding counts are how an operator tells "model asked for the wrong names" from "registry lost tools" in production events."""
        from app.agents.tools.core.retrieval import get_retrieve_tools_function
        from shared.py.wide_events import log

        log.reset()
        fn = get_retrieve_tools_function(include_subagents=True)
        store = MagicMock()
        config: dict = {"configurable": {"user_id": "u1"}}

        mock_registry = MagicMock()
        mock_registry.get_tool_names.return_value = ["TOOL_A", "TOOL_B"]
        mock_registry.get_category.return_value = SimpleNamespace(require_integration=False)

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.agents.tools.execute.resolver.resolve_tool",
                new=AsyncMock(return_value=None),
            ),
        ):
            await fn(
                store=store,
                config=config,
                exact_tool_names=["TOOL_A", "TOOL_C"],
            )

        assert log.get()["tool_retrieval"] == {
            "mode": "binding",
            "tools_requested": 2,
            "tools_bound": 1,
            "tools_proxied": 0,
            "tools_filtered": 1,
            "tools_not_connected": 0,
        }

    async def test_names_beside_a_query_load_and_the_query_is_not_run(self):
        """What the tool's own description promises the model for a call that passes both."""
        from app.agents.tools.core.retrieval import get_retrieve_tools_function

        store = AsyncMock()
        registry = MagicMock()
        registry.get_tool_names.return_value = ["plan_tasks"]
        registry.get_category.return_value = SimpleNamespace(require_integration=False)
        with patch(
            "app.agents.tools.core.retrieval.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ):
            result = await get_retrieve_tools_function()(
                store=store,
                config={"configurable": {"user_id": "u1"}},
                query="plan my work",
                exact_tool_names=["plan_tasks"],
            )

        assert result["tools_to_bind"] == ["plan_tasks"]
        assert store.mock_calls == []

    @pytest.mark.asyncio
    async def test_returns_corrective_when_no_args(self):
        from app.agents.tools.core.retrieval import get_retrieve_tools_function

        fn = get_retrieve_tools_function()
        store = MagicMock()
        config: dict = {"configurable": {"user_id": "u1"}}

        with patch(
            "app.agents.tools.core.retrieval.get_tool_registry",
            new_callable=AsyncMock,
            return_value=MagicMock(),
        ):
            # The real no-usable-argument call is an empty list (a plain-array schema can't send
            # null); it returns corrective guidance instead of raising, so a recoverable model
            # slip doesn't abort the executor turn.
            result = await fn(store=store, config=config, exact_tool_names=[])

        assert result["tools_to_bind"] == []
        assert result["response"] == [
            "retrieve_tools received no usable argument (an empty exact_tool_names counts "
            "as none). Next step: pass query='what you want to do' to discover, or "
            "exact_tool_names=['TOOL_NAME'] to bind a known tool."
        ]

    @pytest.mark.asyncio
    async def test_binding_mode_validates_tools(self):
        from app.agents.tools.core.retrieval import get_retrieve_tools_function

        fn = get_retrieve_tools_function(include_subagents=True)
        store = MagicMock()
        config: dict = {"configurable": {"user_id": "u1"}}

        mock_registry = MagicMock()
        mock_registry.get_tool_names.return_value = ["TOOL_A", "TOOL_B"]
        mock_registry.get_category.return_value = SimpleNamespace(require_integration=False)

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.agents.tools.execute.resolver.resolve_tool",
                new=AsyncMock(return_value=None),
            ),
        ):
            result = await fn(
                store=store,
                config=config,
                exact_tool_names=["TOOL_A", "TOOL_C"],
            )

        assert "TOOL_A" in result["tools_to_bind"]
        assert "TOOL_C" not in result["tools_to_bind"]

    @pytest.mark.asyncio
    async def test_binding_mode_reports_subagent_names_as_unknown(self):
        from app.agents.tools.core.retrieval import get_retrieve_tools_function

        fn = get_retrieve_tools_function(include_subagents=True)
        store = MagicMock()
        config: dict = {"configurable": {"user_id": "u1"}}

        mock_registry = MagicMock()
        mock_registry.get_tool_names.return_value = ["TOOL_A"]
        mock_registry.get_category.return_value = SimpleNamespace(require_integration=False)

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.agents.tools.execute.resolver.resolve_tool",
                new=AsyncMock(return_value=None),
            ),
        ):
            result = await fn(
                store=store,
                config=config,
                exact_tool_names=["subagent:gmail"],
            )

        # A pointer-shaped name (here a legacy subagent: one) names an
        # integration: never bound, and the model is pointed at activation.
        assert result["tools_to_bind"] == []
        assert result["response_text"] == (
            "gmail is an integration, not a tool, so nothing was bound for it: "
            'call activate_integration(integration_id="gmail") to load its tools.'
        )
        assert "handoff" not in result["response_text"]

    @pytest.mark.asyncio
    async def test_binding_mode_filters_subagents_when_disabled(self):
        from app.agents.tools.core.retrieval import get_retrieve_tools_function

        fn = get_retrieve_tools_function(include_subagents=False)
        store = MagicMock()
        config: dict = {"configurable": {"user_id": "u1"}}

        mock_registry = MagicMock()
        mock_registry.get_tool_names.return_value = ["TOOL_A"]
        mock_registry.get_category.return_value = SimpleNamespace(require_integration=False)

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.agents.tools.execute.resolver.resolve_tool",
                new=AsyncMock(return_value=None),
            ),
        ):
            result = await fn(
                store=store,
                config=config,
                exact_tool_names=["TOOL_A", "subagent:gmail"],
            )

        assert "TOOL_A" in result["tools_to_bind"]
        assert "subagent:gmail" not in result["tools_to_bind"]


class TestRetrieveToolsDiscovery:
    @pytest.mark.asyncio
    async def test_discovery_mode_stamps_the_wide_event(self):
        """Discovery telemetry answers "did the index have anything?" vs "did the filter drop it?" — pinned field by field, counts included."""
        from types import SimpleNamespace

        from app.agents.tools.core.retrieval import get_retrieve_tools_function
        from shared.py.wide_events import log

        log.reset()
        fn = get_retrieve_tools_function(include_subagents=False, limit=5)
        store = search_store(
            lambda _op: [
                SimpleNamespace(key="TOOL_A", score=0.9, namespace=("general",), value={}),
                SimpleNamespace(key="TOOL_B", score=0.8, namespace=("general",), value={}),
            ]
        )
        config: dict = {"configurable": {"user_id": "u1"}}

        mock_registry = MagicMock()
        # Only TOOL_A is a known tool — TOOL_B is filtered out downstream.
        mock_registry.get_tool_names.return_value = ["TOOL_A"]

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.agents.tools.core.retrieval._get_user_context",
                new_callable=AsyncMock,
                return_value=({"general"}, {}),
            ),
            patch(
                "app.agents.tools.core.retrieval._user_mcp_tools",
                new_callable=AsyncMock,
                return_value=retrieval._UserMcpTools(set(), {}),
            ),
        ):
            await fn(store=store, config=config, query="send email", exact_tool_names=[])

        assert log.get()["tool_retrieval"] == {
            "mode": "discovery",
            "query": user_text_shape("send email"),
            "tool_space": "general",
            "user_id": "u1",
            "namespaces_searched": ["general"],
            "tools_discovered": 1,
            "tools_bound": 0,
            "tools_proxied": 0,
            "catalog_hits": 2,
            "public_hits": 0,
            "per_namespace_hits": {"general": 2},
            "candidates_after_filter": 1,
            "catalog_preview": ["('general',)::TOOL_A", "('general',)::TOOL_B"],
            "active_namespaces": [],
            "not_connected": [],
        }

    @pytest.mark.asyncio
    async def test_discovery_mode(self):
        from app.agents.tools.core.retrieval import get_retrieve_tools_function

        fn = get_retrieve_tools_function(include_subagents=False, limit=5)
        store = search_store(lambda _op: [])
        config: dict = {"configurable": {"user_id": "u1"}}

        mock_registry = MagicMock()
        mock_registry.get_tool_names.return_value = ["TOOL_A"]

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.agents.tools.core.retrieval._get_user_context",
                new_callable=AsyncMock,
                # connected_integrations is now dict[str, str | None], not set
                return_value=({"general"}, {}),
            ),
        ):
            # Pass exact_tool_names=[] explicitly — the Field() default is a FieldInfo
            # object (truthy) when called directly, not an empty list.
            result = await fn(store=store, config=config, query="send email", exact_tool_names=[])

        assert result["tools_to_bind"] == []
        assert isinstance(result["response"], list)

    @pytest.mark.asyncio
    async def test_discovery_uses_metadata_fallback_for_user_id(self):
        from app.agents.tools.core.retrieval import get_retrieve_tools_function

        fn = get_retrieve_tools_function(include_subagents=False)
        store = search_store(lambda _op: [])
        config: dict = {
            "configurable": {},
            "metadata": {"user_id": "from_metadata"},
        }

        mock_registry = MagicMock()
        mock_registry.get_tool_names.return_value = []

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.agents.tools.core.retrieval._get_user_context",
                new_callable=AsyncMock,
                # connected_integrations is now dict[str, str | None], not set
                return_value=({"general"}, {}),
            ) as mock_ctx,
        ):
            # Pass exact_tool_names=[] explicitly — the Field() default is a FieldInfo
            # object (truthy) when called directly, not an empty list.
            await fn(store=store, config=config, query="test", exact_tool_names=[])

        # user_id should have been resolved from metadata
        mock_ctx.assert_called_once()
        assert mock_ctx.call_args[0][0] == "from_metadata"


# ---------------------------------------------------------------------------
# Activated-namespace discovery
# ---------------------------------------------------------------------------


class TestActivatedNamespaceDiscovery:
    def _github_hit(self):
        item = MagicMock()
        item.key = "GITHUB_LIST_PULL_REQUESTS"
        item.score = 0.9
        item.namespace = ("github",)
        return item

    @pytest.mark.asyncio
    async def test_active_integration_namespace_is_searched(self):
        """An activated integration's tools must be discoverable from the activating run: discovery searches its namespace, so the "use retrieve_tools for the rest" the activation reply promises works."""
        from app.agents.tools.core import retrieval

        seen: list = []

        def answer(op):
            seen.append(op.namespace_prefix)
            return [self._github_hit()] if op.namespace_prefix == ("github",) else []

        store = search_store(answer)
        config: dict = {"configurable": {"user_id": "u1", "conversation_id": "c1"}}

        registry = MagicMock()
        registry.get_tool_names.return_value = ["GITHUB_LIST_PULL_REQUESTS"]
        category = MagicMock()
        # Genuinely delegated, like the real GITHUB category: the hit must
        # still survive because the namespace was activated in-conversation.
        category.is_delegated = True
        registry.get_category_of_tool.return_value = "github_cat"
        registry.get_category.return_value = category

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=registry,
            ),
            patch(
                "app.agents.tools.core.retrieval._get_user_context",
                new_callable=AsyncMock,
                return_value=({"general"}, {}),
            ),
            patch(
                "app.agents.tools.core.retrieval.get_active",
                new_callable=AsyncMock,
                return_value={"github"},
            ) as get_active,
        ):
            fn = retrieval.get_retrieve_tools_function(tool_space="general")
            result = await fn(
                store=store, config=config, query="list pull requests", exact_tool_names=[]
            )

        get_active.assert_awaited_once_with("c1")
        assert ("github",) in seen
        assert "GITHUB_LIST_PULL_REQUESTS" in result["response"]

    @pytest.mark.asyncio
    async def test_no_active_integrations_searches_no_extra_namespace(self):
        from app.agents.tools.core import retrieval

        seen: list = []

        def answer(op):
            seen.append(op.namespace_prefix)
            return []

        store = search_store(answer)
        config: dict = {"configurable": {"user_id": "u1", "conversation_id": "c1"}}

        registry = MagicMock()
        registry.get_tool_names.return_value = []

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=registry,
            ),
            patch(
                "app.agents.tools.core.retrieval._get_user_context",
                new_callable=AsyncMock,
                return_value=({"general"}, {}),
            ),
            patch(
                "app.agents.tools.core.retrieval.get_active",
                new_callable=AsyncMock,
                return_value=set(),
            ),
        ):
            fn = retrieval.get_retrieve_tools_function(tool_space="general")
            await fn(store=store, config=config, query="list pull requests", exact_tool_names=[])

        assert ("github",) not in seen
        assert set(seen) <= {("general",), ("subagents",)}

    @pytest.mark.asyncio
    async def test_unknown_active_id_is_dropped_with_warning(self):
        """A stamped id that no longer resolves never reaches the store."""
        from app.agents.tools.core import retrieval

        with (
            patch(
                "app.agents.tools.core.retrieval.get_active",
                new_callable=AsyncMock,
                return_value={"deleted_integration"},
            ) as get_active,
            patch.object(
                retrieval, "get_integration_target", new=AsyncMock(return_value=None)
            ) as get_target,
        ):
            async with captured_wide_event() as event:
                assert await retrieval._active_integration_targets("c1") == {}

        get_active.assert_awaited_once_with("c1")
        get_target.assert_awaited_once_with("deleted_integration")
        (warning,) = event["warnings"]
        assert warning["msg"].endswith("Activated integration no longer resolves; not searching it")
        assert warning["integration_id"] == "deleted_integration"


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Activated-namespace exemption: activated tools surface as real tools
# ---------------------------------------------------------------------------


class TestActivatedNamespaceTools:
    """An activated integration's tools must reach the model as tools (run via execute), never as subagent pointers — and only that namespace is exempt: every other delegated tool stays hidden."""

    def _delegated_hit(self, key="GITHUB_LIST_PULL_REQUESTS", namespace=("github",)):
        item = MagicMock()
        item.key = key
        item.score = 0.9
        item.namespace = namespace
        return item

    def _delegated_registry(self):
        registry = MagicMock()
        registry.get_category_of_tool.return_value = "GITHUB"
        category = MagicMock()
        category.is_delegated = True
        registry.get_category.return_value = category
        return registry

    def test_activated_namespace_delegated_hit_survives(self):
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        result = _process_catalog_search_result(
            [self._delegated_hit()],
            {"GITHUB_LIST_PULL_REQUESTS"},
            self._delegated_registry(),
            retrieval._HitFilter(include_subagents=True, active_namespaces={"github"}),
        )
        assert [r["id"] for r in result] == ["GITHUB_LIST_PULL_REQUESTS"]

    def test_non_activated_delegated_hit_still_dropped(self):
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        result = _process_catalog_search_result(
            [self._delegated_hit()],
            {"GITHUB_LIST_PULL_REQUESTS"},
            self._delegated_registry(),
            retrieval._HitFilter(include_subagents=True, active_namespaces={"gmail"}),
        )
        assert result == []

    def test_no_stamp_still_drops(self):
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        result = _process_catalog_search_result(
            [self._delegated_hit()],
            {"GITHUB_LIST_PULL_REQUESTS"},
            self._delegated_registry(),
            retrieval._HitFilter(include_subagents=True, active_namespaces=set()),
        )
        assert result == []

    @pytest.mark.asyncio
    async def test_discovery_end_to_end_no_provider_subagent_surface(self):
        """The reported bug: a github-namespace pgvector hit reached the model as nothing (delegated filter) next to a subagent:github pointer."""
        import json

        from app.agents.tools.core import retrieval
        from shared.py.wide_events import log

        item = MagicMock()
        item.key = "GITHUB_LIST_PULL_REQUESTS"
        item.score = 0.9
        item.namespace = ("github",)

        store = search_store(lambda op: [item] if op.namespace_prefix == ("github",) else [])
        config: dict = {"configurable": {"user_id": "u1", "conversation_id": "c1"}}

        registry = self._delegated_registry()
        registry.get_tool_names.return_value = ["GITHUB_LIST_PULL_REQUESTS"]
        registry.get_tool_meta.return_value = None

        log.reset()
        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=registry,
            ),
            patch(
                "app.agents.tools.core.retrieval._get_user_context",
                new_callable=AsyncMock,
                return_value=({"general", "github"}, {"github": "GitHub"}),
            ),
            patch(
                "app.agents.tools.core.retrieval.get_active",
                new_callable=AsyncMock,
                return_value={"github"},
            ),
            patch(
                "app.agents.tools.core.retrieval._user_mcp_tools",
                new_callable=AsyncMock,
                return_value=retrieval._UserMcpTools(set(), {}),
            ),
            patch(
                "app.agents.tools.core.retrieval.search_public_integrations",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            fn = retrieval.get_retrieve_tools_function(tool_space="general")
            result = await fn(
                store=store, config=config, query="list pull requests", exact_tool_names=[]
            )

        assert "GITHUB_LIST_PULL_REQUESTS" in result["response"]
        assert not [e for e in result["response"] if e.startswith("subagent:")]
        body = json.loads(result["response_text"])
        assert body["mcp_integrations"] == []
        assert body["new_integrations"] == []
        assert "handoff" not in result["response_text"]

    def test_mcp_pointer_in_subagents_namespace_survives(self):
        """Custom MCP pointers (source=='custom') render as mcp_integration: entries the model activates."""
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        item = self._delegated_hit("my-mcp", namespace=("subagents",))
        item.value = {"name": "My MCP", "source": "custom", "tool_namespace": "my-mcp.dev"}
        registry = MagicMock()
        result = _process_catalog_search_result(
            [item],
            set(),
            registry,
            retrieval._HitFilter(
                include_subagents=True,
                connected_integration_ids={"my-mcp"},
            ),
        )
        assert [r["id"] for r in result] == ["mcp_integration:my-mcp (My MCP)"]

    def test_stale_provider_doc_in_subagents_namespace_dropped(self):
        """Docs with an unknown source (pre-removal provider entries that were re-tagged, never "custom" or "mcp") never surface, even though the namespace is searched."""
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        item = self._delegated_hit("github", namespace=("subagents",))
        item.value = {"name": "GitHub", "source": "provider"}
        registry = MagicMock()
        result = _process_catalog_search_result(
            [item],
            {"github"},
            registry,
            retrieval._HitFilter(include_subagents=True),
        )
        assert result == []

    def test_static_mcp_pointer_in_subagents_namespace_survives(self):
        """Static registry MCP pointers (source=='mcp', keyed "subagent:<id>" by the seed) render as mcp_integration:<id> entries."""
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        item = self._delegated_hit("subagent:notes", namespace=("subagents",))
        item.value = {"name": "Notes", "source": "mcp", "integration_id": "notes"}
        registry = MagicMock()
        result = _process_catalog_search_result(
            [item],
            set(),
            registry,
            retrieval._HitFilter(include_subagents=True),
        )
        assert [r["id"] for r in result] == ["mcp_integration:notes (Notes)"]

    def test_legacy_pointer_without_source_is_treated_as_mcp(self):
        """Docs written before the source field existed carry no source; they are the static pointers the seed used to write, so they surface."""
        from app.agents.tools.core.retrieval import _process_catalog_search_result

        item = self._delegated_hit("subagent:notes", namespace=("subagents",))
        item.value = {"name": "Notes"}
        registry = MagicMock()
        result = _process_catalog_search_result(
            [item],
            set(),
            registry,
            retrieval._HitFilter(include_subagents=True),
        )
        assert [r["id"] for r in result] == ["mcp_integration:notes (Notes)"]

    @pytest.mark.asyncio
    async def test_public_hits_render_as_integration_entries(self):
        """Marketplace hits render as integration: entries — activatable, never handed off."""
        from app.agents.tools.core.retrieval import _process_search_results

        registry = MagicMock()
        public = [
            PublicIntegrationSearchHit(integration_id="linear", name="Linear", relevance_score=0.7)
        ]
        processed = _process_search_results(
            [public],
            set(),
            registry,
            retrieval._HitFilter(include_subagents=True),
        )
        assert processed == [{"id": "integration:linear (Linear)", "score": 0.7}]


def _search_item(
    key: str, namespace: tuple[str, ...], score: float = 0.5, value: dict[str, object] | None = None
) -> SearchItem:
    now = datetime.now(UTC)
    return SearchItem(
        namespace=namespace,
        key=key,
        value=value or {},
        created_at=now,
        updated_at=now,
        score=score,
    )


@pytest.mark.unit
class TestSearchPlanForActivatedNamespaces:
    def test_each_activated_namespace_is_searched_once_at_the_callers_limit(self) -> None:
        ops = retrieval._build_search_ops(
            "open a pr",
            retrieval._RetrievalScope(user_id="u1", tool_space="gmail", include_subagents=False),
            {"gmail"},
            limit=10,
            active_namespaces={"general", "gmail", "github"},
        )
        assert _namespaces_and_limits(ops) == [
            (("gmail",), 10),
            (("general",), 5),
            (("github",), 10),
        ]
        assert {op.query for op in ops} == {"open a pr"}

    def test_a_desktop_session_also_searches_the_desktop_namespace(self) -> None:
        ops = retrieval._build_search_ops(
            "click save",
            retrieval._RetrievalScope(
                user_id="u1", tool_space="general", include_subagents=False, include_desktop=True
            ),
            {"general"},
            limit=25,
        )
        assert _namespaces_and_limits(ops) == [(("general",), 25), (("desktop",), 10)]
        assert {op.query for op in ops} == {"click save"}


@pytest.mark.unit
class TestCatalogHitsWithRealSearchItems:
    def test_a_stale_pointer_is_dropped_without_hiding_the_hits_after_it(self) -> None:
        stale = _search_item(
            "github", ("subagents",), value={"name": "GitHub", "source": "provider"}
        )
        pointer = _search_item(
            "my-mcp",
            ("subagents",),
            0.7,
            {"name": "My MCP", "source": "custom", "tool_namespace": "my-mcp.dev"},
        )
        result = retrieval._process_catalog_search_result(
            [stale, pointer],
            set(),
            MagicMock(),
            retrieval._HitFilter(
                include_subagents=True,
                connected_integration_ids={"my-mcp"},
            ),
        )
        assert result == [{"id": "mcp_integration:my-mcp (My MCP)", "score": 0.7}]

    def test_pointers_are_skipped_for_a_scoped_agent_without_hiding_its_tools(self) -> None:
        hits = [
            _search_item("my-mcp", ("subagents",), 0.9, {"name": "My MCP", "source": "custom"}),
            _search_item("GMAIL_SEND_EMAIL", ("gmail",), 0.8),
        ]
        result = retrieval._process_catalog_search_result(
            hits,
            {"GMAIL_SEND_EMAIL"},
            MagicMock(),
            retrieval._HitFilter(include_subagents=False),
        )
        assert result == [{"id": "GMAIL_SEND_EMAIL", "score": 0.8}]

    def test_a_pointer_doc_that_did_not_unpickle_to_a_dict_is_dropped(self) -> None:
        """A stored value is whatever was written, so the dict annotation on SearchItem is a claim, not a guarantee."""
        now = datetime.now(UTC)
        corrupt = SearchItem(
            namespace=("subagents",),
            key="old",
            value=cast(dict[str, object], "corrupt"),
            created_at=now,
            updated_at=now,
            score=0.9,
        )
        pointer = _search_item("my-mcp", ("subagents",), 0.7, {"name": "My MCP", "source": "mcp"})
        result = retrieval._process_catalog_search_result(
            [corrupt, pointer],
            set(),
            MagicMock(),
            retrieval._HitFilter(include_subagents=True),
        )
        assert result == [{"id": "mcp_integration:my-mcp (My MCP)", "score": 0.7}]

    def test_a_scoped_agent_sees_only_web_tools_from_general_without_losing_its_own(
        self,
    ) -> None:
        registry = MagicMock()
        registry.get_category_of_tool.return_value = None
        hits = [
            _search_item("create_todo", ("general",), 0.9),
            _search_item(retrieval.WEBPAGE_TOOLS[0], ("general",), 0.8),
            _search_item("GMAIL_SEND_EMAIL", ("gmail",), 0.7),
        ]
        result = retrieval._process_catalog_search_result(
            hits,
            {"create_todo", retrieval.WEBPAGE_TOOLS[0], "GMAIL_SEND_EMAIL"},
            registry,
            retrieval._HitFilter(include_subagents=False, tool_space="gmail"),
        )
        assert [hit["id"] for hit in result] == [retrieval.WEBPAGE_TOOLS[0], "GMAIL_SEND_EMAIL"]

    def test_a_delegated_hit_is_dropped_without_hiding_the_hits_after_it(self) -> None:
        registry = MagicMock()
        registry.get_category_of_tool.side_effect = lambda key: (
            "GITHUB" if key.startswith("GITHUB") else None
        )
        registry.get_category.return_value = SimpleNamespace(is_delegated=True)
        hits = [
            _search_item("GITHUB_LIST_PULL_REQUESTS", ("github",), 0.9),
            _search_item("GMAIL_SEND_EMAIL", ("gmail",), 0.8),
        ]
        result = retrieval._process_catalog_search_result(
            hits,
            {"GITHUB_LIST_PULL_REQUESTS", "GMAIL_SEND_EMAIL"},
            registry,
            retrieval._HitFilter(include_subagents=True),
        )
        assert result == [{"id": "GMAIL_SEND_EMAIL", "score": 0.8}]


@pytest.mark.unit
class TestDiscoveryResponseGuidance:
    def test_pointer_entries_add_their_own_next_steps(self) -> None:
        text = retrieval._render_discovery_response(
            retrieval._RankedHits(
                ["mcp_integration:my-mcp (My MCP)", "integration:linear (Linear)"], 2, 25
            ),
            MagicMock(),
            {},
            "track issues",
            (),
            False,
        )
        body = json.loads(text)
        assert body["mcp_integrations"] == [{"id": "my-mcp", "name": "My MCP"}]
        assert body["new_integrations"] == [{"id": "linear", "name": "Linear"}]
        assert body["next"] == (
            "Load with retrieve_tools(exact_tool_names=[...]): internal tools bind and are "
            "called by name, integration tools (ALLCAPS) return schemas to run via execute "
            "and are never bound. Act on integrations yourself. "
            "mcp_integrations are MCP integrations whose tools are not loaded yet: "
            'call activate_integration(integration_id="<id>") to load one, then run '
            "its tools yourself via execute. "
            "new_integrations are not connected yet: call activate_integration(id) anyway "
            "— that call is what shows the user the connect card."
        )

    def test_unnamed_pointers_carry_only_their_id(self) -> None:
        text = retrieval._render_discovery_response(
            retrieval._RankedHits(["mcp_integration:my-mcp", "integration:linear"], 2, 25),
            MagicMock(),
            {},
            None,
            (),
            False,
        )
        body = json.loads(text)
        assert body["mcp_integrations"] == [{"id": "my-mcp"}]
        assert body["new_integrations"] == [{"id": "linear"}]


def _internal_tool(name: str, words: int) -> BaseTool:
    def run(query: str) -> str:
        return query

    return StructuredTool.from_function(run, name=name, description="word " * words)


#: Together the first two leave no room for the third, and the fourth still fits.
_RANKED = {
    "send_note": _internal_tool("send_note", 400),
    "make_chart": _internal_tool("make_chart", 500),
    "huge_tool": _internal_tool("huge_tool", 400),
    "tiny_tool": _internal_tool("tiny_tool", 5),
}


@pytest.mark.unit
class TestASearchLoadsItsBestMatches:
    """Regression: every search needed a second call to load the tool it had just found."""

    async def _load(
        self, hits: Sequence[str], bindable: set[str], doc: str = "## GMAIL_X doc"
    ) -> "retrieval._LoadedMatches":
        docs = AsyncMock(return_value=[doc] if doc else [])
        registry = MagicMock()
        registry.get_tool_meta.side_effect = lambda name: (
            SimpleNamespace(tool=_RANKED[name]) if name in _RANKED else None
        )
        registry.get_category_of_tool.side_effect = lambda name: name
        registry.get_category.side_effect = lambda name: SimpleNamespace(
            require_integration=name.isupper()
        )
        with patch.object(retrieval, "_render_proxied_docs", docs):
            loaded = await retrieval._load_best_matches(
                retrieval._RetrievalScope("u1", "general", True), registry, hits, bindable, set()
            )
        # A user's own MCP tool is only readable as that user.
        assert {call.args[0] for call in docs.await_args_list} <= {"u1"}
        return loaded

    async def test_the_top_matches_load_in_rank_order_each_as_its_kind_is_used(self) -> None:
        loaded = await self._load(["send_note", "GMAIL_X", "tiny_tool"], set(_RANKED))

        assert loaded == (["send_note", "tiny_tool"], {"GMAIL_X": "## GMAIL_X doc"})

    async def test_only_the_top_few_load(self) -> None:
        loaded = await self._load(["GMAIL_X", "GMAIL_Y", "GMAIL_Z", "tiny_tool"], set(_RANKED))

        assert (loaded.bound, list(loaded.docs)) == ([], ["GMAIL_X", "GMAIL_Y", "GMAIL_Z"])

    async def test_a_match_with_no_room_left_is_passed_over_for_a_smaller_one(self) -> None:
        with patch.object(retrieval, "SEARCH_LOADS_MAX_TOOLS", 4):
            loaded = await self._load(list(_RANKED), set(_RANKED))

        assert loaded.bound == ["send_note", "make_chart", "tiny_tool"]

    async def test_a_match_this_agent_cannot_call_does_not_stop_the_next(self) -> None:
        loaded = await self._load(["send_note", "tiny_tool"], {"tiny_tool"})

        assert loaded.bound == ["tiny_tool"]

    @pytest.mark.parametrize(
        ("bindable", "loaded"),
        [(None, ["tiny_tool"]), ({"tiny_tool"}, ["tiny_tool"]), ({"other"}, [])],
        ids=["the whole registry", "its own tools", "a tool it does not have"],
    )
    async def test_a_search_loads_only_what_its_agent_can_call_and_says_so(
        self, bindable: set[str] | None, loaded: list[str]
    ) -> None:
        registry = MagicMock()
        registry.get_tool_names.return_value = ["tiny_tool"]
        registry.get_tool_meta.return_value = SimpleNamespace(
            tool=_RANKED["tiny_tool"], destructive=False
        )
        registry.get_category_of_tool.return_value = "general"
        registry.get_category.return_value = SimpleNamespace(
            require_integration=False, is_delegated=False
        )
        store = search_store(
            lambda _op: [
                SimpleNamespace(key="tiny_tool", score=0.9, namespace=("general",), value={})
            ]
        )
        search = retrieval.get_retrieve_tools_function(
            include_subagents=False, bindable_tool_names=bindable
        )
        with (
            patch.object(retrieval, "get_tool_registry", AsyncMock(return_value=registry)),
            patch.object(retrieval, "_get_user_context", AsyncMock(return_value=({"general"}, {}))),
            patch.object(
                retrieval,
                "_user_mcp_tools",
                AsyncMock(return_value=retrieval._UserMcpTools(set(), {})),
            ),
        ):
            result = await search(
                store=store,
                config={"configurable": {"user_id": "u1"}},
                query="a tiny thing",
                exact_tool_names=[],
            )

        assert result["tools_to_bind"] == loaded
        assert ("Loaded, call directly by name now: tiny_tool." in result["response_text"]) is bool(
            loaded
        )

    async def test_the_cap_is_met_exactly(self) -> None:
        full = "d" * retrieval.SEARCH_LOADS_MAX_CHARS

        assert (await self._load(["GMAIL_X"], set(), full)).docs == {"GMAIL_X": full}
        assert (await self._load(["GMAIL_X"], set(), full + "d")).docs == {}

    @pytest.mark.parametrize(
        ("hits", "bindable", "doc"),
        [
            pytest.param(["mcp_integration:x (X)"], set(), "doc", id="an app, not a tool"),
            pytest.param(["tiny_tool"], set(), "doc", id="not this agent's to call"),
            pytest.param(["GMAIL_X"], set(), "", id="its schema could not be read"),
            pytest.param([], set(_RANKED), "doc", id="nothing found"),
        ],
    )
    async def test_what_cannot_be_used_is_not_loaded(
        self, hits: list[str], bindable: set[str], doc: str
    ) -> None:
        assert await self._load(hits, bindable, doc) == ([], {})

    def test_the_answer_says_what_is_ready_and_carries_the_schemas(self) -> None:
        registry = MagicMock()
        registry.get_category_of_tool.return_value = "general"
        registry.get_tool_meta.return_value = None
        text = retrieval._render_discovery_response(
            retrieval._RankedHits(
                ["send_note", "tiny_tool", "GMAIL_X", "GMAIL_Y", "make_chart"],
                5,
                25,
                retrieval._LoadedMatches(
                    ["send_note", "tiny_tool"],
                    {"GMAIL_X": "## GMAIL_X doc", "GMAIL_Y": "## GMAIL_Y doc"},
                ),
            ),
            registry,
            {},
            "send a note",
            (),
            False,
        )

        payload, *docs = text.split("\n\n")
        assert docs == ["## GMAIL_X doc", "## GMAIL_Y doc"]
        assert json.loads(payload)["next"] == (
            "Loaded, call directly by name now: send_note, tiny_tool. "
            "Loaded, run via execute with the schemas below: GMAIL_X, GMAIL_Y. "
            "Load any other listed with retrieve_tools(exact_tool_names=[...]): internal tools "
            "bind and are called by name, integration tools (ALLCAPS) return schemas to run via "
            "execute and are never bound. Act on integrations yourself."
        )


@pytest.mark.unit
class TestDiscoveryCallContract:
    async def test_discovery_scopes_user_context_and_caps_results_at_the_limit(self) -> None:
        store = search_store(
            lambda _op: [
                _search_item("GMAIL_SEND_EMAIL", ("gmail",), 0.9),
                _search_item("GMAIL_FETCH_EMAILS", ("gmail",), 0.8),
            ]
        )
        registry = MagicMock()
        registry.get_tool_names.return_value = ["GMAIL_SEND_EMAIL", "GMAIL_FETCH_EMAILS"]
        user_context = AsyncMock(return_value=({"gmail"}, {}))
        with (
            patch.object(retrieval, "get_tool_registry", new=AsyncMock(return_value=registry)),
            patch.object(retrieval, "_get_user_context", new=user_context),
            patch.object(
                retrieval,
                "_user_mcp_tools",
                new=AsyncMock(return_value=retrieval._UserMcpTools(set(), {})),
            ),
            patch.object(retrieval, "get_active", new=AsyncMock(return_value=set())),
        ):
            fn = retrieval.get_retrieve_tools_function(
                tool_space="gmail", include_subagents=False, limit=1
            )
            result = await fn(
                store=store,
                config={"configurable": {"user_id": "u1"}},
                query="send",
                exact_tool_names=[],
            )
        user_context.assert_awaited_once_with("u1", "gmail", False)
        assert result["response"] == ["GMAIL_SEND_EMAIL"]


async def _discover(query: str, status: dict[str, bool], configurable: dict[str, str]) -> dict:
    """Run a discovery call whose searches all come back empty — no public-store hits."""
    store = search_store(lambda _op: [])
    registry = MagicMock()
    registry.get_tool_names.return_value = []
    with (
        patch.object(retrieval, "get_tool_registry", new=AsyncMock(return_value=registry)),
        patch.object(retrieval, "_get_user_context", new=AsyncMock(return_value=({"general"}, {}))),
        patch.object(
            retrieval,
            "_user_mcp_tools",
            new=AsyncMock(return_value=retrieval._UserMcpTools(set(), {})),
        ),
        patch.object(retrieval, "get_active", new=AsyncMock(return_value=set())),
        patch.object(retrieval, "search_public_integrations", new=AsyncMock(return_value=[])),
        patch(
            "app.services.oauth.oauth_service.get_all_integrations_status",
            new=AsyncMock(return_value=status),
        ),
    ):
        fn = retrieval.get_retrieve_tools_function()
        result = await fn(
            store=store,
            config={"configurable": {"user_id": "u1", **configurable}},
            query=query,
            exact_tool_names=[],
        )
    return json.loads(result["response_text"])


@pytest.mark.unit
class TestDiscoveryNamesAnUnconnectedIntegration:
    """A query naming an unconnected platform integration says so, with no public-store hit.

    Live: "Google Calendar list events for today" with Google Calendar unconnected
    matched only unrelated general tools, and the next step sent the model to bind
    them — 14 identical queries in one run.
    """

    @pytest.mark.regression
    async def test_an_interactive_run_is_told_to_activate_it_once(self) -> None:
        body = await _discover(
            "Google Calendar list events for today", {"googlecalendar": False}, {}
        )

        assert body["not_connected"] == [{"id": "googlecalendar", "name": "Google Calendar"}]
        assert body["next"].startswith("Google Calendar needs to be connected")
        assert 'activate_integration(integration_id="googlecalendar")' in body["next"]

    @pytest.mark.regression
    async def test_a_background_run_is_told_to_report_it_and_carry_on(self) -> None:
        body = await _discover(
            "Google Calendar list events for today",
            {"googlecalendar": False},
            {"execution_mode": "background"},
        )

        assert body["not_connected"] == [{"id": "googlecalendar", "name": "Google Calendar"}]
        assert "carry on with the rest of the task" in body["next"]
        assert "activate_integration" not in body["next"]

    async def test_a_connected_integration_named_in_the_query_is_not_flagged(self) -> None:
        body = await _discover(
            "Google Calendar list events for today", {"googlecalendar": True}, {}
        )

        assert "not_connected" not in body
        assert "needs to be connected" not in body["next"]


def _calendar() -> "retrieval._UnconnectedIntegration":
    return retrieval._UnconnectedIntegration("googlecalendar", "Google Calendar")


def _gmail() -> "retrieval._UnconnectedIntegration":
    return retrieval._UnconnectedIntegration("gmail", "Gmail")


def _provider(provider_id: str, name: str, managed_by: str = "composio") -> SimpleNamespace:
    return SimpleNamespace(id=provider_id, name=name, managed_by=managed_by)


@pytest.mark.unit
class TestNotConnectedLine:
    def test_an_interactive_run_is_sent_to_activate_it_once(self) -> None:
        assert retrieval._not_connected_line(_calendar(), False) == (
            "Google Calendar needs to be connected: none of its tools can run until the user "
            "connects it, so do not search for or re-request them. Call "
            'activate_integration(integration_id="googlecalendar") once: that shows the user '
            "the connect card."
        )

    def test_a_background_run_names_the_requested_tools_and_carries_on(self) -> None:
        line = retrieval._not_connected_line(
            _calendar(), True, ["GOOGLECALENDAR_EVENTS_LIST", "GOOGLECALENDAR_CREATE_EVENT"]
        )

        assert line == (
            "Google Calendar needs to be connected: none of its tools "
            "(GOOGLECALENDAR_EVENTS_LIST, GOOGLECALENDAR_CREATE_EVENT) can run until the user "
            "connects it, so do not search for or re-request them. This is a background run and "
            "no user is present to connect it: record in your result that Google Calendar is not "
            "connected, then carry on with the rest of the task."
        )


@pytest.mark.unit
class TestUnconnectedForTools:
    async def test_each_tool_of_an_unconnected_integration_is_mapped_to_it(self) -> None:
        status = AsyncMock(return_value={"gmail": False, "googlecalendar": True})
        with patch.object(retrieval, "check_multiple_integrations_status", new=status):
            unconnected = await retrieval._unconnected_for_tools(
                "u1",
                ["web_search", "GMAIL_SEND_EMAIL", "GOOGLECALENDAR_EVENTS_LIST", "GMAIL_FETCH"],
            )

        assert unconnected == {"GMAIL_SEND_EMAIL": _gmail(), "GMAIL_FETCH": _gmail()}
        status.assert_awaited_once()
        ids, user_id = last_await(status).args
        assert sorted(ids) == ["gmail", "googlecalendar"]
        assert user_id == "u1"

    @pytest.mark.parametrize(
        ("user_id", "tool_names"),
        [(None, ["GMAIL_SEND_EMAIL"]), ("u1", ["web_search", "handoff"]), ("u1", [])],
    )
    async def test_no_user_or_no_integration_tool_reads_no_status(
        self, user_id: str | None, tool_names: list[str]
    ) -> None:
        status = AsyncMock(return_value={})
        with patch.object(retrieval, "check_multiple_integrations_status", new=status):
            assert await retrieval._unconnected_for_tools(user_id, tool_names) == {}
        status.assert_not_awaited()


@pytest.mark.unit
class TestUnconnectedNamedIn:
    async def test_named_providers_the_user_has_not_connected_are_returned(self) -> None:
        named = [
            _provider("linear_mcp", "Linear", managed_by="mcp"),
            _provider("googlecalendar", "Google Calendar"),
            _provider("gmail", "Gmail"),
        ]
        status = AsyncMock(return_value={"googlecalendar": False, "gmail": True})
        with (
            patch.object(retrieval, "providers_named_in", return_value=named),
            patch.object(retrieval, "check_multiple_integrations_status", new=status),
        ):
            unconnected = await retrieval._unconnected_named_in("u1", "calendar and gmail")

        assert unconnected == [_calendar()]
        status.assert_awaited_once_with(["googlecalendar", "gmail"], "u1")

    @pytest.mark.parametrize(("user_id", "query"), [(None, "Google Calendar"), ("u1", None)])
    async def test_no_user_or_no_query_reads_no_status(
        self, user_id: str | None, query: str | None
    ) -> None:
        status = AsyncMock(return_value={})
        with (
            patch.object(
                retrieval,
                "providers_named_in",
                return_value=[_provider("googlecalendar", "Google Calendar")],
            ),
            patch.object(retrieval, "check_multiple_integrations_status", new=status),
        ):
            assert await retrieval._unconnected_named_in(user_id, query) == []
        status.assert_not_awaited()

    async def test_a_query_naming_only_mcp_providers_reads_no_status(self) -> None:
        status = AsyncMock(return_value={})
        with (
            patch.object(
                retrieval,
                "providers_named_in",
                return_value=[_provider("linear_mcp", "Linear", managed_by="mcp")],
            ),
            patch.object(retrieval, "check_multiple_integrations_status", new=status),
        ):
            assert await retrieval._unconnected_named_in("u1", "Linear issues") == []
        status.assert_not_awaited()


@pytest.mark.unit
class TestDiscoveryWithUnconnectedIntegrations:
    def test_with_no_other_match_their_lines_are_the_whole_next_step(self) -> None:
        body = json.loads(
            retrieval._render_discovery_response(
                retrieval._RankedHits([], 0, 25),
                MagicMock(),
                {},
                "calendar and mail",
                [_calendar(), _gmail()],
                False,
            )
        )

        assert body["next"] == (
            f"{retrieval._not_connected_line(_calendar(), False)} "
            f"{retrieval._not_connected_line(_gmail(), False)}"
        )
        assert "search_matched_nothing" not in body


_CUSTOM_MCP = CustomMcpSubagent(
    id="abc123def456",
    name="Acme MCP",
    managed_by="mcp",
    mcp_config=MCPConfig(server_url="https://mcp.acme.dev/v1", requires_auth=True),
)
_OWN_NAMESPACE = "mcp.acme.dev/v1"
_OTHER_NAMESPACE = "mcp.rival.dev"


@pytest.mark.unit
class TestActivatedMcpIntegrations:
    async def test_a_stamped_custom_mcp_resolves_to_its_url_derived_namespace(self) -> None:
        get_server_url = AsyncMock(return_value="https://mcp.acme.dev/v1")
        with patch.object(IntegrationResolver, "get_server_url", new=get_server_url):
            spaces = await retrieval._active_tool_spaces({_CUSTOM_MCP.id: _CUSTOM_MCP})

        assert spaces == {"mcp.acme.dev/v1"}
        get_server_url.assert_awaited_once_with(_CUSTOM_MCP.id)

    async def test_a_stamped_platform_integration_resolves_to_its_tool_space(self) -> None:
        github = get_subagent_by_id("github")
        assert github is not None

        assert await retrieval._active_tool_spaces({"github": github}) == {github.config.tool_space}

    def test_an_entitled_stamped_custom_namespace_is_searched(self) -> None:
        ops = retrieval._build_search_ops(
            "list invoices",
            retrieval._RetrievalScope(user_id="u1", tool_space="general", include_subagents=False),
            {"general", "mcp.acme.dev/v1"},
            limit=10,
            active_namespaces={"mcp.acme.dev/v1"},
        )
        assert _namespaces_and_limits(ops) == [(("general",), 10), (("mcp.acme.dev/v1",), 10)]

    async def test_a_stamped_namespace_the_user_is_not_entitled_to_is_never_searched(
        self,
    ) -> None:
        """Another user's custom MCP namespace stays unsearched even when stamped: the stamp is not the entitlement."""
        async with captured_wide_event() as event:
            ops = retrieval._build_search_ops(
                "list invoices",
                retrieval._RetrievalScope(
                    user_id="u1", tool_space="general", include_subagents=False
                ),
                {"general"},
                limit=10,
                active_namespaces={"mcp.other-user.dev"},
            )
        assert _namespaces_and_limits(ops) == [(("general",), 10)]
        (warning,) = event["warnings"]
        assert warning["namespace"] == "mcp.other-user.dev"

    @pytest.mark.usefixtures("core_tool_registry")
    async def test_only_activated_per_user_mcps_are_warmed_for_their_tool_names(self) -> None:
        github = get_subagent_by_id("github")
        assert github is not None
        mcp_client = MagicMock()
        mcp_client.named_tools = AsyncMock(
            return_value={"warm_mcp": [_live_mcp_tool("WARM_TOOL", "warm_mcp")]}
        )
        mcp_client.ensure_connected = AsyncMock(
            return_value=[_live_mcp_tool("ACME_INVOICES", _CUSTOM_MCP.id)]
        )

        with (
            patch.object(retrieval, "get_mcp_client", new=AsyncMock(return_value=mcp_client)),
            patch.object(retrieval, "_target_tool_space", new=AsyncMock(return_value="mcp.acme")),
        ):
            tools = await retrieval._user_mcp_tools(
                "u1", {_CUSTOM_MCP.id: _CUSTOM_MCP, "github": github}
            )

        assert tools.names == {"WARM_TOOL", "ACME_INVOICES"}
        mcp_client.ensure_connected.assert_awaited_once_with(_CUSTOM_MCP.id)

    @pytest.mark.usefixtures("core_tool_registry")
    async def test_an_activated_mcps_catalog_keys_map_to_the_users_prefixed_names(self) -> None:
        """Seen on this branch: pgvector keys a collided tool search, the user holds acme_search, so discovery dropped it."""
        renamed = _live_mcp_tool("search", _CUSTOM_MCP.id)
        renamed.name = "acme_search"
        mcp_client = MagicMock()
        mcp_client.named_tools = AsyncMock(return_value={})
        mcp_client.ensure_connected = AsyncMock(
            return_value=[renamed, _live_mcp_tool("invoices", _CUSTOM_MCP.id)]
        )

        with (
            patch.object(retrieval, "get_mcp_client", new=AsyncMock(return_value=mcp_client)),
            patch.object(retrieval, "_target_tool_space", new=AsyncMock(return_value="mcp.acme")),
        ):
            tools = await retrieval._user_mcp_tools("u1", {_CUSTOM_MCP.id: _CUSTOM_MCP})

        assert tools.live_by_index_key == {
            "mcp.acme": {"search": "acme_search", "invoices": "invoices"}
        }

    def test_a_collided_catalog_hit_surfaces_under_the_users_live_name(self) -> None:
        hit = MagicMock(key="search", namespace=("mcp.acme",), score=0.9, value={})
        registry = MagicMock()
        registry.get_category_of_tool.return_value = None

        result = retrieval._process_catalog_search_result(
            [hit],
            {"acme_search"},
            registry,
            retrieval._HitFilter(
                include_subagents=True,
                active_namespaces={"mcp.acme"},
                mcp_live_names={"mcp.acme": {"search": "acme_search"}},
            ),
        )

        assert result == [{"id": "acme_search", "score": 0.9}]

    def test_two_servers_exposing_search_both_surface_under_their_own_prefixed_names(self) -> None:
        """Seen on this branch: with posthog and context7 both exposing search, discovery returned neither."""
        posthog = [_live_mcp_tool("search", "posthog", "PostHog")]
        context7 = [_live_mcp_tool("search", "context7", "Context7")]
        names = tool_naming.gaia_names_by_integration(
            {
                "posthog": tool_naming.live_server_tool_names(posthog),
                "context7": tool_naming.live_server_tool_names(context7),
            },
            set(),
        )
        posthog = tool_naming.named_copies(posthog, names["posthog"])
        context7 = tool_naming.named_copies(context7, names["context7"])
        live_names = {
            "mcp.posthog": tool_naming.live_names_by_index_key(posthog, set()),
            "mcp.context7": tool_naming.live_names_by_index_key(context7, set()),
        }
        registry = MagicMock()
        registry.get_category_of_tool.return_value = None

        hits = retrieval._process_catalog_search_result(
            [
                MagicMock(key="search", namespace=("mcp.posthog",), score=0.9, value={}),
                MagicMock(key="search", namespace=("mcp.context7",), score=0.8, value={}),
            ],
            {tool.name for tool in [*posthog, *context7]},
            registry,
            retrieval._HitFilter(
                include_subagents=True,
                active_namespaces={"mcp.posthog", "mcp.context7"},
                mcp_live_names=live_names,
            ),
        )

        assert hits == [
            {"id": "posthog_search", "score": 0.9},
            {"id": "context7_search", "score": 0.8},
        ]

    async def test_without_an_activation_no_mcp_is_connected(self) -> None:
        mcp_client = MagicMock()
        mcp_client.named_tools = AsyncMock(
            return_value={"warm_mcp": [_live_mcp_tool("WARM_TOOL", "warm_mcp")]}
        )
        mcp_client.ensure_connected = AsyncMock()

        with patch.object(retrieval, "get_mcp_client", new=AsyncMock(return_value=mcp_client)):
            assert (await retrieval._user_mcp_tools("u1")).names == {"WARM_TOOL"}

        mcp_client.ensure_connected.assert_not_awaited()

    @pytest.mark.usefixtures("core_tool_registry")
    async def test_an_unreachable_activated_mcp_keeps_the_rest_and_warns(self) -> None:
        mcp_client = MagicMock()
        mcp_client.named_tools = AsyncMock(
            return_value={"warm_mcp": [_live_mcp_tool("WARM_TOOL", "warm_mcp")]}
        )
        mcp_client.ensure_connected = AsyncMock(side_effect=ConnectionError("down"))

        with patch.object(retrieval, "get_mcp_client", new=AsyncMock(return_value=mcp_client)):
            async with captured_wide_event() as event:
                tools = await retrieval._user_mcp_tools("u1", {_CUSTOM_MCP.id: _CUSTOM_MCP})

        assert tools.names == {"WARM_TOOL"}
        (warning,) = event["warnings"]
        assert warning["integration_id"] == _CUSTOM_MCP.id
        assert warning["error_type"] == "ConnectionError"


def _live_mcp_tool(server_name: str, integration_id: str, source_name: str = "Acme") -> BaseTool:
    """Build a live MCP tool as MCPClient holds it, stamped with its server identity."""
    tool = StructuredTool.from_function(func=lambda: "", name=server_name, description="")
    stamp_tool_metadata([tool], integration_id, "https://mcp.acme.dev", source_name)
    return tool


@pytest.mark.unit
class TestMcpIntegrationPointers:
    def test_a_custom_mcp_pointer_renders_as_an_activate_integration_entry(self) -> None:
        pointer = _search_item(
            _CUSTOM_MCP.id,
            ("subagents",),
            0.8,
            {"name": "Acme MCP", "source": "custom", "tool_namespace": _OWN_NAMESPACE},
        )
        (hit,) = retrieval._process_catalog_search_result(
            [pointer],
            set(),
            MagicMock(),
            retrieval._HitFilter(
                include_subagents=True,
                connected_integration_ids={_CUSTOM_MCP.id},
            ),
        )
        text = retrieval._render_discovery_response(
            retrieval._RankedHits([hit["id"]], 1, 25),
            MagicMock(),
            {},
            "invoices",
            (),
            False,
        )

        body = json.loads(text)
        assert body["mcp_integrations"] == [{"id": _CUSTOM_MCP.id, "name": "Acme MCP"}]
        assert 'activate_integration(integration_id="<id>")' in body["next"]
        assert "handoff" not in text
        assert "subagent" not in text

    def test_a_pointer_passed_as_a_tool_name_is_routed_to_activation(self) -> None:
        triage = retrieval._triage_exact_names(
            [f"mcp_integration:{_CUSTOM_MCP.id} (Acme MCP)", "TOOL_A"],
            MagicMock(),
            {"TOOL_A"},
            {"TOOL_A"},
            set(),
            include_desktop=False,
        )

        assert triage.pointers == [_CUSTOM_MCP.id]
        assert triage.validated == ["TOOL_A"]
        assert triage.unknown == []
        assert retrieval._binding_guidance([], {}, False, triage.pointers) == [
            f"{_CUSTOM_MCP.id} is an integration, not a tool, so nothing was bound for it: "
            f'call activate_integration(integration_id="{_CUSTOM_MCP.id}") to load its tools.'
        ]


async def _discovered_pointers(connected_ids: set[str], pointers: list[SearchItem]) -> list[str]:
    """Run discovery for a user connected to connected_ids; return its mcp_integration: entries."""

    store = search_store(lambda op: pointers if op.namespace_prefix == ("subagents",) else [])
    registry = MagicMock()
    registry.get_tool_names.return_value = []
    registry.get_tool_meta.return_value = None
    user_context = ({"general", "subagents", _OWN_NAMESPACE}, dict.fromkeys(connected_ids))
    with (
        patch.object(retrieval, "get_tool_registry", new=AsyncMock(return_value=registry)),
        patch.object(retrieval, "_get_user_context", new=AsyncMock(return_value=user_context)),
        patch.object(retrieval, "get_active", new=AsyncMock(return_value=set())),
        patch.object(
            retrieval,
            "_user_mcp_tools",
            new=AsyncMock(return_value=retrieval._UserMcpTools(set(), {})),
        ),
        patch.object(retrieval, "_unconnected_named_in", new=AsyncMock(return_value=[])),
        patch.object(retrieval, "search_public_integrations", new=AsyncMock(return_value=[])),
    ):
        fn = retrieval.get_retrieve_tools_function(tool_space="general")
        result = await fn(
            store=store,
            config={"configurable": {"user_id": "user-b", "conversation_id": "c1"}},
            query="list invoices",
            exact_tool_names=[],
        )
    return [e for e in result["response"] if e.startswith("mcp_integration:")]


@pytest.mark.unit
class TestCustomMcpPointerEntitlement:
    async def test_another_users_custom_pointer_is_not_returned(self) -> None:
        pointer = _search_item(
            "rival1234567",
            ("subagents",),
            0.9,
            {"name": "Rival MCP", "source": "custom", "tool_namespace": _OTHER_NAMESPACE},
        )

        assert await _discovered_pointers({_CUSTOM_MCP.id}, [pointer]) == []

    async def test_another_users_pointer_at_the_same_server_url_is_not_returned(self) -> None:
        """Seen on this branch: the URL-derived namespace is shared, so a second user's pointer at the same server leaked."""
        pointer = _search_item(
            "rival1234567",
            ("subagents",),
            0.9,
            {"name": "Rival MCP", "source": "custom", "tool_namespace": _OWN_NAMESPACE},
        )

        assert await _discovered_pointers({_CUSTOM_MCP.id}, [pointer]) == []

    async def test_the_users_own_custom_pointer_is_returned(self) -> None:
        pointer = _search_item(
            _CUSTOM_MCP.id,
            ("subagents",),
            0.9,
            {"name": "Acme MCP", "source": "custom", "tool_namespace": _OWN_NAMESPACE},
        )

        assert await _discovered_pointers({_CUSTOM_MCP.id}, [pointer]) == [
            f"mcp_integration:{_CUSTOM_MCP.id} (Acme MCP)"
        ]

    async def test_an_own_pointer_written_before_tool_namespace_existed_is_returned(self) -> None:
        legacy = _search_item(
            _CUSTOM_MCP.id, ("subagents",), 0.9, {"name": "Acme MCP", "source": "custom"}
        )

        assert await _discovered_pointers({_CUSTOM_MCP.id}, [legacy]) == [
            f"mcp_integration:{_CUSTOM_MCP.id} (Acme MCP)"
        ]

    async def test_a_platform_pointer_is_returned_without_a_connection(self) -> None:
        pointer = _search_item(
            "subagent:notes",
            ("subagents",),
            0.9,
            {"name": "Notes", "source": "mcp", "tool_namespace": "notes"},
        )

        assert await _discovered_pointers(set(), [pointer]) == ["mcp_integration:notes (Notes)"]


@pytest.mark.unit
class TestConnectedInactiveProviderDiscovery:
    async def test_query_naming_connected_inactive_provider_guides_activation(self) -> None:
        """Querying for a connected but unactivated app (like Google Drive) surfaces its activation id."""
        store = search_store(lambda _op: [])
        mock_registry = MagicMock()
        mock_registry.get_tool_names.return_value = []
        mock_registry.get_category_of_tool.return_value = None
        mock_registry.get_tool_meta.return_value = None

        with (
            patch(
                "app.agents.tools.core.retrieval.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.agents.tools.core.retrieval._get_user_context",
                new_callable=AsyncMock,
                return_value=({"general", "googledrive"}, {"googledrive": "Google Drive"}),
            ),
            patch(
                "app.agents.tools.core.retrieval._active_integration_targets",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                "app.agents.tools.core.retrieval._user_mcp_tools",
                new_callable=AsyncMock,
                return_value=retrieval._UserMcpTools(set(), {}),
            ),
            patch(
                "app.agents.tools.core.retrieval.search_public_integrations",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "app.agents.tools.core.retrieval._unconnected_named_in",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            fn = retrieval.get_retrieve_tools_function(tool_space="general")
            result = await fn(
                store=store,
                config={"configurable": {"user_id": "u1", "conversation_id": "c1"}},
                query="List my 5 most recent Google Drive files",
                exact_tool_names=[],
            )

        payload = json.loads(result["response_text"])
        assert payload["connected_integrations_to_activate"] == [
            {"id": "googledrive", "name": "Google Drive"}
        ]
        assert 'activate_integration(integration_id="googledrive")' in payload["next"]
        assert "search_matched_nothing" not in payload
