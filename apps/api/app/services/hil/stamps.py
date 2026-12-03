"""Arguments the approval gate computes from the live world, never takes from the model.

browser_submit's kind is what the click commits (pay, delete, submit, ...), read
off the live element by irreversible.py; the gate asks by it and keys the user's
rules by it. Whatever the model wrote there is replaced. An element the rules
call harmless (a Login, a Next) stamps SUBMIT_NOT_FINAL, which asks nothing. A
kind that cannot be read (no browser, no such element, a page that moved, an
error) is None, which asks every time: the gate fails closed. The same
stamp is taken again when an approved call is redeemed, so a page that changed
since the user was asked runs nothing.
"""

from collections.abc import Mapping

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolCall
from pydantic import TypeAdapter

from app.constants.browser_native import SUBMIT_NOT_FINAL, NativeBrowserTool
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable
from app.services.browser.native.approval import SubmitApproval, submit_kind
from app.services.browser.native.live import BrowserOwner
from app.services.hil.utils import configurable_of, raw_tool_call, unpack_tool_call
from shared.py.wide_events import log

_SUBMIT_APPROVAL: TypeAdapter[SubmitApproval] = TypeAdapter(SubmitApproval)
#: The browser_submit argument the gate stamps: the final kind of the element it clicks.
SUBMIT_KIND_ARGUMENT = "kind"


async def _submit_kind(args: Mapping[str, object], owner: BrowserOwner) -> str | None:
    try:
        approval = _SUBMIT_APPROVAL.validate_python(dict(args))
        kind = await submit_kind(owner, approval)
    except Exception as exc:  # an approval gate must fail closed: an unread kind asks
        log.warning(
            f"{LogTag.HIL} browser_submit kind unread; the call asks",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return None
    return SUBMIT_NOT_FINAL if kind is None else kind.value


async def stamped(
    tool_name: str, args: dict[str, object], user_id: str, conversation_id: str
) -> dict[str, object]:
    """Return args with every gate-computed argument of tool_name set from the live world."""
    if tool_name != NativeBrowserTool.SUBMIT:
        return args
    owner = BrowserOwner(user_id=user_id, conversation_id=conversation_id)
    return {**args, SUBMIT_KIND_ARGUMENT: await _submit_kind(args, owner)}


async def stamped_request(request: ToolCallRequest) -> ToolCallRequest:
    """Return the request with its call's gate-computed arguments stamped, an execute-proxied call's inside its data."""
    call = unpack_tool_call(request)
    if call.name != NativeBrowserTool.SUBMIT:
        return request
    configurable: AgentConfigurable = configurable_of(request)
    args = await stamped(
        call.name,
        call.args,
        configurable.get("user_id") or "",
        configurable.get("conversation_id") or "",
    )
    raw = raw_tool_call(request)
    outer = {**raw.args, "data": args} if raw.name == EXECUTE_TOOL_NAME else args
    tool_call: ToolCall = {**request.tool_call, "args": outer}
    return request.override(tool_call=tool_call)
