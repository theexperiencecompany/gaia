"""Arguments the approval gate computes from the live world, never takes from the model.

browser_submit names a step the browser host's gate stopped (its refusal id). Its kind
(what the step commits: pay, delete, submit, ...), the step and the site come from the
host's own record of that stop, or for held page JavaScript from the judge's verdict
on the browser record; the gate asks by the kind and keys the user's rules by it
(constants/hil.py, GATE_COMPUTED_ARGUMENTS). Whatever the model wrote there is
replaced. A kind that cannot be read (no live browser, an unknown or user-only stop,
an error) is None, which asks every time: the gate fails closed. The refusal id binds
the approval to the one stopped step, and the session stamp to the browser it was on.
"""

from collections.abc import Awaitable, Callable, Mapping

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolCall

from app.browser_host.sandbox_wire import RefusalKind
from app.constants.browser import (
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_REFUSAL_ARGUMENT,
    SUBMIT_SESSION_ARGUMENT,
    SUBMIT_SITE_ARGUMENT,
    SUBMIT_STEP_ARGUMENT,
    BrowserTool,
    IrreversibleKind,
)
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable
from app.services.browser import host_client
from app.services.browser.store import load_record
from app.services.hil.utils import configurable_of, raw_tool_call, unpack_tool_call
from app.utils.sites import host_of
from shared.py.wide_events import log

#: Compute a call's gate-computed arguments from its args, its user and its conversation.
NO_LIVE_BROWSER = "no live browser of this user's in the conversation"

_Stamp = Callable[[Mapping[str, object], str, str], Awaitable[dict[str, object]]]
_SUBMIT_STAMPED = (
    SUBMIT_KIND_ARGUMENT,
    SUBMIT_STEP_ARGUMENT,
    SUBMIT_SITE_ARGUMENT,
    SUBMIT_SESSION_ARGUMENT,
)


async def _submit_stamps(
    args: Mapping[str, object], user_id: str, conversation_id: str
) -> dict[str, object]:
    try:
        refusal_id = str(args[SUBMIT_REFUSAL_ARGUMENT])
        record = await load_record(conversation_id)
        if record is None or record.user_id != user_id:
            raise LookupError(NO_LIVE_BROWSER)
        host = record.host
        refusal = await host_client.read_refusal(host.session_id, refusal_id, host.host_url)
        step = refusal.summary
        if refusal.kind is RefusalKind.NEEDS_APPROVAL:
            kind: IrreversibleKind | None = (
                IrreversibleKind(refusal.category) if refusal.category else None
            )
        elif refusal.kind is RefusalKind.NEEDS_CHECK and refusal_id in record.judged:
            judged = record.judged[refusal_id]
            kind, step = judged.kind, judged.step
        else:
            kind = None
    except Exception as exc:  # an approval gate must fail closed: an unread kind asks
        log.warning(
            f"{LogTag.HIL} browser_submit kind unread; the call asks",
            error=str(exc),
            error_type=type(exc).__name__,
        )
        return dict.fromkeys(_SUBMIT_STAMPED)
    return {
        SUBMIT_KIND_ARGUMENT: kind.value if kind else None,
        SUBMIT_STEP_ARGUMENT: step,
        SUBMIT_SITE_ARGUMENT: host_of(refusal.url),
        SUBMIT_SESSION_ARGUMENT: host.session_id,
    }


#: How each tool with a gate-computed argument (GATE_COMPUTED_ARGUMENTS) is stamped.
_STAMPS: dict[str, _Stamp] = {BrowserTool.SUBMIT: _submit_stamps}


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
