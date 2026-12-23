"""browser_open binds the tools that drive the browser it opened, once, and only when it opened one."""

from __future__ import annotations

from langchain_core.messages import ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command
import pytest

from app.agents.middleware import BigtoolToolRuntime
from app.agents.middleware.browser_session_tools import BrowserSessionToolsMiddleware
from app.constants.browser import BROWSER_SESSION_TOOLS, BrowserTool

pytestmark = pytest.mark.unit

_ALL_SESSION_TOOLS = [tool.value for tool in BROWSER_SESSION_TOOLS]


def _result(name: str = BrowserTool.OPEN, *, status: str = "success") -> ToolMessage:
    return ToolMessage(
        content="Opened shop.test", name=name, tool_call_id="call-0", id="r0", status=status
    )


def _request(selected: list[str] | None, *, stateless: bool = False) -> ToolCallRequest:
    return ToolCallRequest(
        tool_call={"id": "call-0", "name": BrowserTool.OPEN, "args": {}},
        tool=None,
        state=None if stateless else {"messages": [], "selected_tool_ids": selected or []},
        runtime=BigtoolToolRuntime.from_graph_context({"configurable": {}}),
    )


async def _run(
    result: ToolMessage | Command[str], request: ToolCallRequest
) -> ToolMessage | Command[str]:
    async def handler(_: ToolCallRequest) -> ToolMessage | Command[str]:
        return result

    return await BrowserSessionToolsMiddleware().awrap_tool_call(request, handler)


async def test_an_opened_browser_binds_every_session_tool_beside_its_result() -> None:
    opened = _result()

    answer = await _run(opened, _request([]))

    assert isinstance(answer, Command)
    assert answer.update == {"messages": [opened], "selected_tool_ids": _ALL_SESSION_TOOLS}
    assert BrowserTool.OPEN not in _ALL_SESSION_TOOLS


async def test_only_the_session_tools_not_yet_bound_are_added() -> None:
    answer = await _run(_result(), _request(_ALL_SESSION_TOOLS[:1]))

    assert isinstance(answer, Command)
    assert isinstance(answer.update, dict)
    assert answer.update["selected_tool_ids"] == _ALL_SESSION_TOOLS[1:]


async def test_a_second_open_with_every_tool_bound_passes_its_result_through() -> None:
    opened = _result()

    assert await _run(opened, _request(_ALL_SESSION_TOOLS)) is opened


async def test_an_open_that_failed_binds_nothing() -> None:
    failed = _result(status="error")

    assert await _run(failed, _request([])) is failed


async def test_another_tool_s_result_and_a_command_pass_through() -> None:
    other = _result(BrowserTool.CLOSE)
    wrapped: Command[str] = Command[str](update={"messages": [_result()]})

    assert await _run(other, _request([])) is other
    assert await _run(wrapped, _request([])) is wrapped


async def test_an_open_with_no_graph_state_is_refused_naming_why() -> None:
    with pytest.raises(ValueError, match=r"^browser_open ran with no graph state to bind"):
        await _run(_result(), _request(None, stateless=True))


async def test_the_tool_receives_the_middleware_s_own_request() -> None:
    request = _request([])
    seen: list[ToolCallRequest] = []

    async def handler(received: ToolCallRequest) -> ToolMessage:
        seen.append(received)
        return _result(BrowserTool.CLOSE)

    await BrowserSessionToolsMiddleware().awrap_tool_call(request, handler)

    assert seen == [request]
