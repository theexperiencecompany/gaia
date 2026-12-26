"""A tool registered after a graph was built is that graph's to load: apps register on first activation."""

from unittest.mock import patch

from langchain_core.tools import tool
import pytest

from app.agents.context.tiers import AgentTier
from app.agents.tools.core import retrieval
from app.agents.tools.core.registry import (
    CategoryOptions,
    CategoryRisk,
    ToolRegistry,
    get_tool_registry,
    init_tool_registry,
)
from app.core.lazy_loader import providers
from tests.e2e._harness.agent_requests import DONE, agent_requests, load

pytestmark = pytest.mark.e2e


@tool
async def LATEMAIL_ADD_LABEL(message_id: str) -> str:
    """Add a label to a message."""
    return f"labelled {message_id}"


@pytest.mark.parametrize(
    "tier", [AgentTier.EXECUTOR, pytest.param(AgentTier.SPAWN, marks=pytest.mark.regression)]
)
async def test_an_app_first_activated_after_the_graph_was_built_is_loadable(
    tier: AgentTier,
) -> None:
    """Regression: the tool came back as another agent's, and the user was told to reconnect a connected app."""
    if not providers.is_initialized("tool_registry"):
        init_tool_registry()
    registry = await get_tool_registry()

    async def activated_since() -> ToolRegistry:
        registry._add_category(
            "latemail",
            tools=[LATEMAIL_ADD_LABEL],
            options=CategoryOptions(
                require_integration=True,
                integration_name="latemail",
                is_delegated=True,
                space="latemail",
            ),
            risk=CategoryRisk(read_tools=None, destructive_tools=None),
        )
        return registry

    # The load reads the registry once the graph is up, so the app registers in between.
    with patch.object(retrieval, "get_tool_registry", activated_since):
        try:
            bodies = await agent_requests(tier, [load("LATEMAIL_ADD_LABEL"), DONE])
        finally:
            del registry._categories["latemail"], registry._tools_by_name["LATEMAIL_ADD_LABEL"]

    (answer,) = [i for i in bodies[1]["input"] if i.get("type") == "function_call_output"]
    assert "## LATEMAIL_ADD_LABEL" in answer["output"]
