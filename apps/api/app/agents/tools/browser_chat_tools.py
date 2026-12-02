"""Comms' tools for what the user says to a paused browser step: finish it, or stop the browser task.

Each acts on the step this chat is asked to finish, found from the turn
(chat_task.py), and only on a turn answering the user's own message. The
result is a short fact for the model to reply from.
"""

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from app.constants.browser import HandoffDecision, HandoffStatus
from app.models.agent_models import agent_configurable
from app.services.analytics_service import capture
from app.services.browser.chat_task import paused_step, user_message_turn
from app.services.browser.handoff import cancel_handoff, resolve_handoff
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserHandoffResolved
from shared.py.wide_events import log

_NOT_A_USER_TURN = (
    "Nothing changed: only a reply to the user's own message can act on their browser task."
)
_NOTHING_PAUSED = "No browser step is waiting on the user, so nothing changed."
_REDIRECT_NEEDS_NOTE = (
    "Nothing changed: a redirect needs the user's new instruction in note, in full."
)
_SETTLED_ALREADY = "The paused step had already ended ({status}) before this, so nothing changed."
_CONTINUES = "The browser task carries on. Its result reaches the user in its own message."
_CONTINUES_WITH_NOTE = (
    "The browser task carries on with the user's note. Its result reaches the user in its "
    "own message."
)
_REDIRECTED = (
    "The browser task skipped the paused step and now follows the new instruction. Its result "
    "reaches the user in its own message."
)
_STOPPED = "Stopped the browser task."


class _StepDoneArgs(BaseModel):
    """What the model passes browser_step_done; the defaults live here, where the schema reads them."""

    note: str | None = Field(
        default=None,
        description="Anything the user asked for beyond saying they finished, in their words "
        "('ok done, also grab the photo' -> 'also grab the photo'). Leave it out for a bare "
        "'done'. With redirect, the whole new instruction.",
    )
    redirect: bool = Field(
        default=False,
        description="True when the user will NOT do the paused step and says what to do instead "
        "('never mind the login, just tell me X'). note then holds the new instruction.",
    )


@tool(args_schema=_StepDoneArgs)
async def browser_step_done(config: RunnableConfig, note: str | None, redirect: bool) -> str:
    """Tell the paused browser task the user finished its step in the live view, so it carries on.

    Use it only while a <browser_task> note says a step is waiting, and only when
    the user says they finished it ("done", "logged in", "ok go ahead") or
    replaces it with something else to do (redirect=true). A question about the
    step, or "not yet", is not finishing it: the task keeps waiting.
    """
    turn = user_message_turn(agent_configurable(config))
    if turn is None:
        return _NOT_A_USER_TURN
    note = (note or "").strip() or None
    if redirect and note is None:
        return _REDIRECT_NEEDS_NOTE
    paused = await paused_step(turn)
    if paused is None:
        return _NOTHING_PAUSED
    status = await resolve_handoff(
        paused.handoff_id, HandoffDecision.CONTINUE, turn.user_id, message=note, redirect=redirect
    )
    log.set_ns("browser", handoff_id=paused.handoff_id, step_done_from_chat=True, redirect=redirect)
    if status is None:
        return _NOTHING_PAUSED
    if status is not HandoffStatus.COMPLETED:
        return _SETTLED_ALREADY.format(status=status.value)
    if redirect:
        return _REDIRECTED
    return _CONTINUES_WITH_NOTE if note else _CONTINUES


@tool
async def stop_browser_task(config: RunnableConfig) -> str:
    """Stop the browser task waiting on the user in this chat.

    Use it when the user says to stop or cancel it ("stop", "cancel that", "forget it")
    while a <browser_task> note shows a step waiting on them. It stops only the
    browser task; cancel_executor([]) is for stopping everything.
    """
    turn = user_message_turn(agent_configurable(config))
    if turn is None:
        return _NOT_A_USER_TURN
    paused = await paused_step(turn)
    if paused is None:
        return _NOTHING_PAUSED
    status = await cancel_handoff(paused.handoff_id)
    log.set_ns("browser", handoff_id=paused.handoff_id, stopped_from_chat=True)
    if status is not HandoffStatus.CANCELLED:
        return _SETTLED_ALREADY.format(status=status.value)
    capture(
        UserId(turn.user_id),
        BrowserHandoffResolved(decision=HandoffDecision.CANCEL.value, with_note=False),
    )
    return _STOPPED
