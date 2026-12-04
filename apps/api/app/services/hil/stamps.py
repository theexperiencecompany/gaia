"""Arguments the approval gate computes from the live world, never takes from the model.

browser_submit's kind is what the click commits (pay, delete, submit, ...) and its
terms are the terms it accepts, both read off the live element by irreversible.py;
the gate asks by the kind, keys the user's rules by it (constants/hil.py,
GATE_COMPUTED_ARGUMENTS), and its question names the terms. Whatever the model
wrote there is replaced. An element the rules call harmless (a Login, a Next)
stamps NotFinal.NOT_FINAL, which asks nothing. A kind that
cannot be read (no live browser, no such element, a page that moved, an error) is
None, which asks every time: the gate fails closed. The session and form stamps
bind the approval to the browser and the field values the user was asked on. The
same stamps are taken again when an approved call is redeemed, so another browser
or a page that changed since the user was asked runs nothing. Reading them never
changes the browser.
"""

from collections.abc import Awaitable, Callable, Mapping

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolCall
from pydantic import TypeAdapter

from app.constants.browser_native import (
    SUBMIT_FORM_ARGUMENT,
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_SESSION_ARGUMENT,
    SUBMIT_TERMS_ARGUMENT,
    NativeBrowserTool,
    NotFinal,
    SubmitKind,
)
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable
from app.services.browser.native.approval import SubmitApproval, approved_target
from app.services.browser.native.irreversible import Gesture, accepted_terms, final_kind
from app.services.hil.utils import configurable_of, raw_tool_call, unpack_tool_call
from shared.py.wide_events import log

_SUBMIT_APPROVAL: TypeAdapter[SubmitApproval] = TypeAdapter(SubmitApproval)
#: Compute a call's gate-computed arguments from its args, its user and its conversation.
_Stamp = Callable[[Mapping[str, object], str, str], Awaitable[dict[str, object]]]


async def _submit_stamps(
    args: Mapping[str, object], user_id: str, conversation_id: str
) -> dict[str, object]:
    try:
        approval = _SUBMIT_APPROVAL.validate_python(dict(args))
        target = await approved_target(user_id, conversation_id, approval)
    except Exception as exc:  # an approval gate must fail closed: an unread kind asks
        log.warning(
            f"{LogTag.HIL} browser_submit kind unread; the call asks",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return dict.fromkeys(
            (
                SUBMIT_KIND_ARGUMENT,
                SUBMIT_TERMS_ARGUMENT,
                SUBMIT_SESSION_ARGUMENT,
                SUBMIT_FORM_ARGUMENT,
            )
        )
    final: SubmitKind | None = final_kind(target.element, Gesture.CLICK)
    kind: SubmitKind = NotFinal.NOT_FINAL if final is None else final
    return {
        SUBMIT_KIND_ARGUMENT: kind.value,
        SUBMIT_TERMS_ARGUMENT: list(accepted_terms(target.element)),
        SUBMIT_SESSION_ARGUMENT: target.session_id,
        SUBMIT_FORM_ARGUMENT: target.page_state,
    }


#: How each tool with a gate-computed argument (GATE_COMPUTED_ARGUMENTS) is stamped.
_STAMPS: dict[str, _Stamp] = {NativeBrowserTool.SUBMIT: _submit_stamps}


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
