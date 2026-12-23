"""Startup tool preload: integration tools load as schema docs, never as bindings.

Regression contract for the execute-proxy cutover: a subagent's declared
startup tools (auto_bind_tools + extra_initial_tools) split by kind —
internal tools bind into initial_tool_ids as before, while integration
tools (Composio require_integration categories + per-user MCP) are
excluded from binding and instead render as schema docs injected into the
run's context, executed via execute.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.tools.core import retrieval


def _category(*, require_integration: bool, tool_names: list[str]) -> SimpleNamespace:
    return SimpleNamespace(
        require_integration=require_integration,
        tools=[SimpleNamespace(name=n, tool=MagicMock(name=n)) for n in tool_names],
    )


def _registry(
    *,
    integration_names: set[str],
    internal_names: set[str],
) -> MagicMock:
    """Build a registry where ALLCAPS names are integration tools, the rest internal."""
    registry = MagicMock()
    registry.get_category_of_tool.side_effect = (
        lambda n: "int_cat" if n in integration_names else "general"
    )

    def _get_category(name: str) -> SimpleNamespace | None:
        if name == "int_cat":
            return _category(require_integration=True, tool_names=sorted(integration_names))
        if name == "general":
            return _category(require_integration=False, tool_names=sorted(internal_names))
        return None

    registry.get_category.side_effect = _get_category
    registry.get_category_by_space.side_effect = lambda space: (
        _category(require_integration=True, tool_names=sorted(integration_names))
        if space == "gmail"
        else None
    )
    return registry


@pytest.mark.unit
class TestSplitStartupTools:
    async def test_integration_tools_preload_while_internal_tools_bind(self) -> None:
        from app.agents.tools.core import retrieval

        with patch.object(
            retrieval,
            "get_tool_registry",
            new=AsyncMock(
                return_value=_registry(
                    integration_names={"GMAIL_FETCH_MESSAGES"},
                    internal_names={"query_json"},
                )
            ),
        ):
            bind, preload = await retrieval.split_startup_tools(
                None, ["GMAIL_FETCH_MESSAGES", "query_json"]
            )
        assert bind == ["query_json"]
        assert preload == ["GMAIL_FETCH_MESSAGES"]

    async def test_mcp_tool_names_preload(self) -> None:
        from app.agents.tools.core import retrieval

        registry = _registry(integration_names=set(), internal_names=set())
        with patch.object(retrieval, "get_tool_registry", new=AsyncMock(return_value=registry)):
            bind, preload = await retrieval.split_startup_tools(
                "u1", ["MY_MCP_TOOL"], mcp_tool_names={"MY_MCP_TOOL"}
            )
        assert bind == []
        assert preload == ["MY_MCP_TOOL"]

    async def test_empty_declaration_splits_empty(self) -> None:
        from app.agents.tools.core import retrieval

        with patch.object(
            retrieval,
            "get_tool_registry",
            new=AsyncMock(return_value=_registry(integration_names=set(), internal_names=set())),
        ):
            assert await retrieval.split_startup_tools(None, []) == ([], [])
            assert await retrieval.split_startup_tools(None, None) == ([], [])

    async def test_order_is_stable_and_duplicates_collapse(self) -> None:
        from app.agents.tools.core import retrieval

        with patch.object(
            retrieval,
            "get_tool_registry",
            new=AsyncMock(
                return_value=_registry(
                    integration_names={"GMAIL_A"},
                    internal_names={"query_json"},
                )
            ),
        ):
            bind, preload = await retrieval.split_startup_tools(
                None, ["GMAIL_A", "query_json", "GMAIL_A"]
            )
        assert bind == ["query_json"]
        assert preload == ["GMAIL_A"]

    async def test_mcp_names_are_fetched_for_the_calling_user(self) -> None:
        registry = _registry(integration_names=set(), internal_names=set())
        mcp_names = AsyncMock(return_value=retrieval._UserMcpTools({"MY_MCP_TOOL"}, {}))
        with (
            patch.object(retrieval, "get_tool_registry", new=AsyncMock(return_value=registry)),
            patch.object(retrieval, "_user_mcp_tools", new=mcp_names),
        ):
            bind, preload = await retrieval.split_startup_tools("u1", ["MY_MCP_TOOL"])
        assert (bind, preload) == ([], ["MY_MCP_TOOL"])
        mcp_names.assert_awaited_once_with("u1")


@pytest.mark.unit
class TestRenderPreloadBlock:
    @pytest.mark.usefixtures("no_observed_tool_shapes")
    async def test_renders_docs_with_execute_guidance(self) -> None:
        from langchain_core.tools import tool as langchain_tool

        from app.agents.tools.core import retrieval
        from app.agents.tools.execute.resolver import ResolvedTool

        @langchain_tool
        def GMAIL_FETCH_MESSAGES(thread_id: str) -> str:
            """Fetch one Gmail thread by id."""
            return thread_id

        resolved = ResolvedTool(
            name="GMAIL_FETCH_MESSAGES",
            tool=GMAIL_FETCH_MESSAGES,
            is_integration=True,
        )
        with patch.object(retrieval, "find_tool", new=AsyncMock(return_value=resolved)):
            block = await retrieval.render_preload_block("u1", ["GMAIL_FETCH_MESSAGES"])
        assert "## GMAIL_FETCH_MESSAGES" in block
        assert "execute(" in block
        assert "NOT bound" in block

    async def test_empty_preload_renders_empty(self) -> None:
        from app.agents.tools.core import retrieval

        assert await retrieval.render_preload_block("u1", []) == ""

    async def test_unresolvable_tools_degrade_to_empty_with_warning(self) -> None:
        from app.agents.tools.core import retrieval

        with patch.object(retrieval, "find_tool", new=AsyncMock(return_value=None)):
            assert await retrieval.render_preload_block("u1", ["GMAIL_GHOST"]) == ""
