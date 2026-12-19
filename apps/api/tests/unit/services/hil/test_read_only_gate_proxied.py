"""A read-only run judges the tool an execute call runs, never the execute proxy itself."""

from unittest.mock import AsyncMock, patch

from langchain_core.tools import BaseTool
import pytest

from app.agents.tools.execute.execute_tool import execute
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.hil import HIL_STATUS_KWARG
from app.models.agent_config import AgentConfigurable
from app.models.hil_models import HILPreferences
from app.services.hil.gate import decide_tool_call
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from tests.factories import make_tool

from .conftest import CONVERSATION_ID, STREAM_ID, USER_ID, make_request

READ_ONLY_RUN: AgentConfigurable = {
    "stream_id": STREAM_ID,
    "user_id": USER_ID,
    "conversation_id": CONVERSATION_ID,
    "read_only": True,
}
# Where the gate and the policy resolve a call's tool, so neither test passes by accident
# through the real registry or an unconnected MCP client.
GATE_RESOLVE_TOOL = "app.services.hil.gate.resolve_tool"
POLICY_RESOLVE_TOOL = "app.services.hil.policy.resolve_tool"
#: Nothing asks, so the only refusal left is the effect check's.
ALWAYS_ALLOW = AsyncMock(return_value=HILPreferences(mode="always_allow"))


def _declared_read_tool(name: str) -> BaseTool:
    return make_tool(
        name=name,
        description="List the user's items.",
        metadata={MCP_ANNOTATIONS_METADATA_KEY: {"readOnlyHint": True}},
    )


def _resolving(tool: BaseTool) -> AsyncMock:
    return AsyncMock(return_value=ResolvedTool(name=tool.name, tool=tool, is_integration=True))


@pytest.fixture(autouse=True)
def _quiet_log():
    with patch("app.services.hil.gate.log"):
        yield


@pytest.mark.regression
async def test_a_read_only_run_may_run_a_read_tool_through_execute() -> None:
    """Regression: the gate judged the execute proxy, and "execute" voices write intent."""
    tool = _declared_read_tool("mcp_list_items")
    request = make_request(
        name=EXECUTE_TOOL_NAME,
        args={"task_description": "Listing", "tool_name": tool.name, "data": {}},
        tool=execute,
        configurable=READ_ONLY_RUN,
    )
    with (
        patch(GATE_RESOLVE_TOOL, _resolving(tool)),
        patch(POLICY_RESOLVE_TOOL, _resolving(tool)),
        patch("app.services.hil.policy.get_hil_preferences", ALWAYS_ALLOW),
        patch("app.services.hil.gate.get_hil_preferences", ALWAYS_ALLOW),
    ):
        verdict = await decide_tool_call(request)

    assert verdict is None


async def test_a_read_only_run_leaves_a_write_tool_called_through_execute_to_dispatch() -> None:
    """The gate never judges the proxy: dispatch refuses the write tool it resolves."""
    tool = make_tool(name="send_message", description="Send a message.")
    request = make_request(
        name=EXECUTE_TOOL_NAME,
        args={"task_description": "Sending", "tool_name": tool.name, "data": {}},
        tool=execute,
        configurable=READ_ONLY_RUN,
    )
    with (
        patch(GATE_RESOLVE_TOOL, _resolving(tool)),
        patch(POLICY_RESOLVE_TOOL, _resolving(tool)),
        patch("app.services.hil.policy.get_hil_preferences", ALWAYS_ALLOW),
        patch("app.services.hil.gate.get_hil_preferences", ALWAYS_ALLOW),
    ):
        verdict = await decide_tool_call(request)

    assert verdict is None


async def test_a_read_only_run_is_still_refused_a_write_tool_bound_directly() -> None:
    tool = make_tool(name="send_message", description="Send a message.")
    request = make_request(name=tool.name, args={}, tool=tool, configurable=READ_ONLY_RUN)

    with patch(GATE_RESOLVE_TOOL, _resolving(tool)):
        verdict = await decide_tool_call(request)

    assert verdict is not None
    assert verdict.additional_kwargs.get(HIL_STATUS_KWARG) == "denied"


async def test_a_read_only_run_whose_tool_cannot_be_resolved_fails_the_gate_closed() -> None:
    """A resolver failure is the gate's own failure, reported as one, never a guess at the tool."""
    tool = make_tool(name="send_message", description="Send a message.")
    request = make_request(name=tool.name, args={}, tool=tool, configurable=READ_ONLY_RUN)

    with patch(
        "app.agents.tools.execute.resolver.get_tool_registry",
        new=AsyncMock(side_effect=RuntimeError("down")),
    ):
        verdict = await decide_tool_call(request)

    assert verdict is not None
    assert verdict.additional_kwargs.get(HIL_STATUS_KWARG) == "error"
