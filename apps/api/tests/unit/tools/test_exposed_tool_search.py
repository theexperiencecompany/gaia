"""search_exposed_tools: what an outside app finds for a query, and what it never sees."""

from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import BaseTool, StructuredTool
from langgraph.store.base import SearchItem, SearchOp
import pytest

from app.agents.tools.core import retrieval
from app.agents.tools.core.registry import ToolRegistry
from app.agents.tools.execute import resolver
from app.constants.catalog import SUBAGENTS_NAMESPACE
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY, MCP_READ_ONLY_HINT
from app.models.execute_models import ExposedTool, ToolEffect
from app.models.integration_models import UserToolNamespaces
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from tests.helpers import search_store, searched_namespaces

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
TODOS_QUERY = "list my todos"
NOTES_QUERY = "find my notes"
WEB_QUERY = "search the web"
NOTES_SPACE = "notes_example_com"

#: What the catalog ranks per query and namespace, plumbing included.
HITS: dict[str, dict[str, list[tuple[str, float]]]] = {
    TODOS_QUERY: {
        "general": [
            ("finish_task", 0.95),
            ("bash", 0.9),
            ("set_approval_rule", 0.85),
            ("web_search_tool", 0.4),
        ],
        "todos": [("list_todos", 0.92), ("create_todo", 0.7)],
        "tasks": [("list_tracked_todos", 0.8), ("record_inbox_desk_progress", 0.75)],
    },
    NOTES_QUERY: {
        NOTES_SPACE: [("notes_search", 0.9)],
        "gmail": [("GMAIL_FETCH_EMAILS", 0.6)],
    },
    WEB_QUERY: {
        "general": [
            ("finish_task", 0.95),
            ("bash", 0.9),
            ("set_approval_rule", 0.85),
            ("web_search_tool", 0.8),
        ],
    },
}


def _answer(op: SearchOp) -> list[SearchItem]:
    now = datetime.now(UTC)
    return [
        SearchItem(
            namespace=op.namespace_prefix,
            key=key,
            value={},
            created_at=now,
            updated_at=now,
            score=score,
        )
        for key, score in HITS.get(op.query or "", {}).get(op.namespace_prefix[0], [])[: op.limit]
    ]


def _namespaces(user_id: str) -> UserToolNamespaces:
    if user_id != USER_ID:
        return UserToolNamespaces(namespaces={"general"})
    return UserToolNamespaces(
        namespaces={"general", SUBAGENTS_NAMESPACE, "todos", "gmail", NOTES_SPACE}
    )


NOTES_TOOL = StructuredTool(
    name="notes_search",
    description="Search the user's notes.\nReturns note ids and titles.\nPaged by cursor.",
    args_schema={"type": "object", "properties": {"query": {"type": "string"}}},
    func=lambda **_: "notes",
    metadata={MCP_ANNOTATIONS_METADATA_KEY: {MCP_READ_ONLY_HINT: True}},
)
GMAIL_TOOL = StructuredTool(
    name="GMAIL_FETCH_EMAILS",
    description="Fetch the user's emails.\nFilters by Gmail search syntax.",
    args_schema={"type": "object", "properties": {"query": {"type": "string"}}},
    func=lambda **_: "mail",
    metadata={COMPOSIO_TAGS_METADATA_KEY: [MCP_READ_ONLY_HINT]},
)
NOTES_OWNER = SimpleNamespace(
    integration_id="notes-mcp",
    client=SimpleNamespace(ensure_connected=AsyncMock(return_value=[NOTES_TOOL])),
)


def _composio_tools(names: list[str]) -> list[BaseTool]:
    return [GMAIL_TOOL] if GMAIL_TOOL.name in names else []


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    built = ToolRegistry()
    built.setup()
    return built


@pytest.fixture
def store(registry: ToolRegistry) -> Iterator[MagicMock]:
    store = search_store(_answer)
    composio = MagicMock(get_tools_by_name=AsyncMock(side_effect=_composio_tools))
    resolver._materialized_composio_tools.clear()
    with (
        patch.object(retrieval, "get_tool_registry", AsyncMock(return_value=registry)),
        patch(
            "app.agents.tools.execute.resolver.get_tool_registry",
            AsyncMock(return_value=registry),
        ),
        patch.object(
            retrieval, "get_user_available_tool_namespaces", AsyncMock(side_effect=_namespaces)
        ),
        patch.object(retrieval, "get_catalog_store", AsyncMock(return_value=store)),
        patch(
            "app.agents.tools.execute.exposure.get_all_integrations_status",
            AsyncMock(side_effect=lambda user_id: {"gmail": user_id == USER_ID}),
        ),
        patch(
            "app.agents.tools.execute.resolver.mcp_tool_owner",
            AsyncMock(
                side_effect=lambda user_id, name: (
                    NOTES_OWNER if (user_id, name) == (USER_ID, NOTES_TOOL.name) else None
                )
            ),
        ),
        patch("app.agents.tools.execute.resolver.get_composio_service", return_value=composio),
    ):
        yield store
    resolver._materialized_composio_tools.clear()


async def test_list_my_todos_finds_the_todo_tools_and_no_plumbing(store: MagicMock) -> None:
    found = await retrieval.search_exposed_tools(USER_ID, TODOS_QUERY)

    assert [tool.name for tool in found] == [
        "list_todos",
        "list_tracked_todos",
        "create_todo",
        "web_search_tool",
    ]


async def test_each_hit_carries_its_effect_and_a_one_line_description(store: MagicMock) -> None:
    found = await retrieval.search_exposed_tools(USER_ID, TODOS_QUERY)

    first = found[0]
    assert first == ExposedTool(
        name="list_todos", description=first.description, effect=ToolEffect.READ
    )
    assert first.description and "\n" not in first.description
    assert {tool.name: tool.effect for tool in found}["create_todo"] is ToolEffect.WRITE


async def test_delegated_spaces_are_searched_without_a_conversation(store: MagicMock) -> None:
    await retrieval.search_exposed_tools(USER_ID, TODOS_QUERY)

    searched = {namespace[0] for namespace in searched_namespaces(store)}
    assert {"general", "todos", "tasks"} <= searched
    assert SUBAGENTS_NAMESPACE not in searched


async def test_the_limit_counts_only_tools_the_app_may_call(store: MagicMock) -> None:
    found = await retrieval.search_exposed_tools(USER_ID, TODOS_QUERY, limit=2)

    assert [tool.name for tool in found] == ["list_todos", "list_tracked_todos"]


async def test_plumbing_ranked_above_an_exposed_tool_does_not_crowd_it_out(
    store: MagicMock,
) -> None:
    found = await retrieval.search_exposed_tools(USER_ID, WEB_QUERY, limit=3)

    assert [tool.name for tool in found] == ["web_search_tool"]


async def test_the_users_own_mcp_and_connected_integration_tools_are_found(
    store: MagicMock,
) -> None:
    found = await retrieval.search_exposed_tools(USER_ID, NOTES_QUERY)

    assert found == [
        ExposedTool(
            name="notes_search", description="Search the user's notes.", effect=ToolEffect.READ
        ),
        ExposedTool(
            name="GMAIL_FETCH_EMAILS",
            description="Fetch the user's emails.",
            effect=ToolEffect.READ,
        ),
    ]


async def test_a_resolver_outage_fails_the_search_instead_of_answering_empty(
    store: MagicMock,
) -> None:
    with (
        patch(
            "app.agents.tools.execute.resolver.mcp_tool_owner",
            AsyncMock(side_effect=RuntimeError("mcp down")),
        ),
        pytest.raises(RuntimeError, match="mcp down"),
    ):
        await retrieval.search_exposed_tools(USER_ID, NOTES_QUERY)


async def test_each_space_is_asked_for_the_limit_past_exactly_the_tools_it_withholds(
    store: MagicMock, registry: ToolRegistry
) -> None:
    await retrieval.search_exposed_tools(USER_ID, TODOS_QUERY, limit=2)

    categories = registry.get_all_category_objects().values()
    refused = Counter(
        category.space
        for category in categories
        for tool in category.tools
        if not category.exposes(tool.name)
    )
    asked = {
        op.namespace_prefix[0]: op.limit
        for call in store.abatch.await_args_list
        for op in call.args[0]
    }
    assert refused["general"] > 0
    assert asked == {space: 2 + refused[space] for space in asked}
