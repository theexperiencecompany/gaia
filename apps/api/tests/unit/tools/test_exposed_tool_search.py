"""search_exposed_tools: what an outside app finds for a query, and what it never sees."""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from langgraph.store.base import SearchItem, SearchOp
import pytest

from app.agents.tools.core import retrieval
from app.agents.tools.core.registry import ToolRegistry
from app.constants.catalog import SUBAGENTS_NAMESPACE
from app.models.execute_models import ExposedTool, ToolEffect
from app.models.integration_models import UserToolNamespaces
from tests.helpers import search_store, searched_namespaces

USER_ID = "6812f0b3c9a14e2b7d5a91cc"

#: What the catalog ranks for "list my todos", per namespace, plumbing included.
HITS: dict[str, list[tuple[str, float]]] = {
    "general": [
        ("finish_task", 0.95),
        ("bash", 0.9),
        ("set_approval_rule", 0.85),
        ("web_search_tool", 0.4),
    ],
    "todos": [("list_todos", 0.92), ("create_todo", 0.7)],
    "tasks": [("list_tracked_todos", 0.8), ("record_inbox_desk_progress", 0.75)],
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
        for key, score in HITS.get(op.namespace_prefix[0], [])
    ]


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    built = ToolRegistry()
    built.setup()
    return built


@pytest.fixture
def store(registry: ToolRegistry) -> Iterator[MagicMock]:
    store = search_store(_answer)
    namespaces = UserToolNamespaces(namespaces={"general", SUBAGENTS_NAMESPACE, "todos"})
    with (
        patch.object(retrieval, "get_tool_registry", AsyncMock(return_value=registry)),
        patch(
            "app.agents.tools.execute.resolver.get_tool_registry",
            AsyncMock(return_value=registry),
        ),
        patch.object(
            retrieval, "get_user_available_tool_namespaces", AsyncMock(return_value=namespaces)
        ),
        patch.object(retrieval, "get_catalog_store", AsyncMock(return_value=store)),
        patch(
            "app.agents.tools.execute.exposure.get_all_integrations_status",
            AsyncMock(return_value={}),
        ),
    ):
        yield store


async def test_list_my_todos_finds_the_todo_tools_and_no_plumbing(store: MagicMock) -> None:
    found = await retrieval.search_exposed_tools(USER_ID, "list my todos")

    assert [tool.name for tool in found] == [
        "list_todos",
        "list_tracked_todos",
        "create_todo",
        "web_search_tool",
    ]


async def test_each_hit_carries_its_effect_and_a_one_line_description(store: MagicMock) -> None:
    found = await retrieval.search_exposed_tools(USER_ID, "list my todos")

    first = found[0]
    assert first == ExposedTool(
        name="list_todos", description=first.description, effect=ToolEffect.READ
    )
    assert first.description and "\n" not in first.description
    assert {tool.name: tool.effect for tool in found}["create_todo"] is ToolEffect.WRITE


async def test_delegated_spaces_are_searched_without_a_conversation(store: MagicMock) -> None:
    await retrieval.search_exposed_tools(USER_ID, "list my todos")

    searched = {namespace[0] for namespace in searched_namespaces(store)}
    assert {"general", "todos", "tasks"} <= searched
    assert SUBAGENTS_NAMESPACE not in searched


async def test_the_limit_counts_only_tools_the_app_may_call(store: MagicMock) -> None:
    found = await retrieval.search_exposed_tools(USER_ID, "list my todos", limit=2)

    assert [tool.name for tool in found] == ["list_todos", "list_tracked_todos"]
