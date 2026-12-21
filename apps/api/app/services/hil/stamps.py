"""Arguments the approval gate computes from the live world, never takes from the model.

Each tool with a gate-computed argument (constants/hil.py, GATE_COMPUTED_ARGUMENTS)
registers the stamp that reads them; whatever the model wrote there is replaced.
"""

from collections.abc import Awaitable, Callable, Mapping

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolCall

from app.constants.browser import BrowserTool
from app.constants.execute import EXECUTE_TOOL_NAME
from app.models.agent_models import AgentConfigurable
from app.services.browser.stopped import submit_stamps
from app.services.hil.utils import configurable_of, raw_tool_call, unpack_tool_call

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


async def stamped_request(request: ToolCallRequest) -> ToolCallRequest:
    """Return the request with its call's gate-computed arguments stamped, an execute-proxied call's inside its data."""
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
