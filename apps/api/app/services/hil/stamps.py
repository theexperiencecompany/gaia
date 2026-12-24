"""What the approval gate reads from the live world, never takes from the model.

A proxied call's tool name becomes the one it runs under, so the gate judges the tool that
runs. Each tool with a gate-computed argument (constants/hil.py, GATE_COMPUTED_ARGUMENTS)
registers the stamp that reads them; whatever the model wrote there is replaced.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolCall

from app.agents.tools.execute.resolver import resolve_tool
from app.constants.browser import BrowserTool
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.llm import TOOL_EXECUTION_TIMEOUT_SECONDS
from app.models.agent_models import AgentConfigurable
from app.services.browser.stopped import submit_stamps
from app.services.hil.utils import configurable_of, is_proxied, raw_tool_call, unpack_tool_call

#: Compute a call's gate-computed arguments from its args, its user and its conversation.
_Stamp = Callable[[Mapping[str, object], str, str], Awaitable[dict[str, object]]]

#: How each tool with a gate-computed argument (GATE_COMPUTED_ARGUMENTS) is stamped.
_STAMPS: dict[str, _Stamp] = {BrowserTool.SUBMIT: submit_stamps}


async def stamped(
    tool_name: str, args: dict[str, object], user_id: str, conversation_id: str
) -> dict[str, object]:
    """Return args with every gate-computed argument of tool_name set from the live world."""
    stamp = _STAMPS.get(tool_name)
    if stamp is None:
        return args
    return {**args, **await stamp(args, user_id, conversation_id)}


async def _named_as_it_runs(request: ToolCallRequest) -> ToolCallRequest:
    """Return an execute call under the name its tool runs by: the resolver runs other spellings of it too.

    A name nothing resolves stays: dispatch refuses it. A lookup that fails or hangs raises, so the tool never runs.
    """
    if not is_proxied(request):
        return request
    name = unpack_tool_call(request).name
    configurable: AgentConfigurable = configurable_of(request)
    # A lookup may connect the user's server, and the tool node's own deadline starts after the gate.
    async with asyncio.timeout(TOOL_EXECUTION_TIMEOUT_SECONDS):
        resolved = await resolve_tool(configurable.get("user_id"), name)
    if resolved is None or resolved.name == name:
        return request
    args = {**raw_tool_call(request).args, "tool_name": resolved.name}
    tool_call: ToolCall = {**request.tool_call, "args": args}
    return request.override(tool_call=tool_call)


async def stamped_request(request: ToolCallRequest) -> ToolCallRequest:
    """Return the request as the gate judges it: its tool under the name it runs by, its gate-computed arguments stamped."""
    request = await _named_as_it_runs(request)
    call = unpack_tool_call(request)
    if call.name not in _STAMPS:
        return request
    configurable: AgentConfigurable = configurable_of(request)
    user_id = configurable.get("user_id")
    conversation_id = configurable.get("conversation_id")
    if not user_id or not conversation_id:
        raise ValueError(f"{call.name} reached the approval gate with no user or conversation.")
    args = await stamped(call.name, call.args, user_id, conversation_id)
    raw = raw_tool_call(request)
    outer = {**raw.args, "data": args} if raw.name == EXECUTE_TOOL_NAME else args
    tool_call: ToolCall = {**request.tool_call, "args": outer}
    return request.override(tool_call=tool_call)
