"""A handoff decided by a button: the web card's, or the bot live-view page's.

Done is the user's word in the conversation, so it is sent there as their
message, and that message starts the executor's next run on the same browser.
Stop task is a Stop of the conversation, which releases the browser like any Stop.
Reopen, on the live page of a link that lapsed first, is the user's word too: the run it
starts reopens the paused browser and hands the step over again on a new link.
"""

import uuid

from app.constants.browser import (
    BROWSER_HANDOFF_CARD_DECISION,
    BROWSER_REOPEN_REQUEST,
    HandoffDecision,
    HandoffStatus,
)
from app.constants.log_tags import LogTag
from app.db.repositories.conversations import conversation_repository
from app.models.conversation_send_models import SendMessageRequest
from app.models.user_models import AuthenticatedUser
from app.schemas.browser import LapsedCodeRecord
from app.services.account_deletion.lock import is_being_deleted
from app.services.analytics_service import capture
from app.services.browser.exceptions import BrowserHandoffNotOwned
from app.services.browser.live import settle_handoff
from app.services.browser.live_code import read_lapsed_code, revoke_handoff_live_code
from app.services.browser.paused import load_paused
from app.services.browser.registry import get_handoff_entry
from app.services.conversation.log_store_base import not_found
from app.services.conversation.send import charge_turn, send_message
from app.services.conversation_stop_service import press_stop
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserReopenRequested
from shared.py.wide_events import log


async def decide_handoff_by_button(
    handoff_id: str,
    decision: HandoffDecision,
    user_id: str,
    message: str | None,
    *,
    signed_in_on_phone: bool = False,
) -> HandoffStatus | None:
    """Settle the browser's waiting handoff with the button's decision and act on it.

    Returns the status it settled with, None when no browser waits on that
    handoff any more; raises BrowserHandoffNotOwned for another user's handoff.
    """
    entry = await get_handoff_entry(handoff_id)
    if entry is None:
        return None
    if entry.owner != user_id:
        raise BrowserHandoffNotOwned("Not authorized to resolve this handoff")
    conversation_id = entry.conversation_id
    note = (message or "").strip()
    settled = await settle_handoff(
        conversation_id,
        handoff_id,
        decision,
        with_note=bool(note),
        signed_in_on_phone=signed_in_on_phone,
    )
    if settled is None:
        return None
    await revoke_handoff_live_code(handoff_id)
    log.info(f"{LogTag.BROWSER} Browser handoff decided", handoff_id=handoff_id, status=settled)
    if decision is HandoffDecision.CANCEL:
        await press_stop(conversation_id, user_id)
        return settled
    await _say_as_user(
        conversation_id,
        user_id,
        message_id=f"handoff:{handoff_id}",
        text=BROWSER_HANDOFF_CARD_DECISION.format(
            decision=f"{decision.value}: {note}" if note else decision.value
        ),
    )
    return settled


async def step_still_waiting(code: str) -> LapsedCodeRecord | None:
    """Return the step a lapsed link was sent for while it still waits on the user, its browser paused or about to be; else None.

    None too for an account being deleted: the link needs no sign-in, so it would start a run for them.
    """
    lapsed = await read_lapsed_code(code)
    if lapsed is None or await is_being_deleted(lapsed.user_id):
        return None
    paused = await load_paused(lapsed.conversation_id)
    if paused is not None and paused.handoff_id == lapsed.handoff_id:
        return lapsed
    return lapsed if await get_handoff_entry(lapsed.handoff_id) is not None else None


async def reopen_by_button(code: str) -> LapsedCodeRecord | None:
    """Ask GAIA, as the user, to reopen the browser a lapsed link waited on; None when its step waits no more.

    The link itself opens nothing: the new one goes to the user's own chat.
    """
    lapsed = await step_still_waiting(code)
    if lapsed is None:
        return None
    # The link needs no sign-in, so what it starts counts against its owner's limits.
    await charge_turn(lapsed.user_id)
    await _say_as_user(
        lapsed.conversation_id,
        lapsed.user_id,
        # Never the same id twice: a reopen that failed can be asked for again.
        message_id=f"reopen:{uuid.uuid4().hex}",
        text=BROWSER_REOPEN_REQUEST,
    )
    log.info(f"{LogTag.BROWSER} Browser reopen requested", handoff_id=lapsed.handoff_id)
    capture(UserId(lapsed.user_id), BrowserReopenRequested())
    return lapsed


async def _say_as_user(conversation_id: str, user_id: str, *, message_id: str, text: str) -> None:
    """Send text to the conversation as the user's own message, on the surface it lives on."""
    surface = await conversation_repository.get_source(conversation_id, user_id=user_id)
    if surface is None:
        raise not_found(conversation_id)
    await send_message(
        conversation_id,
        AuthenticatedUser(user_id=user_id),
        SendMessageRequest(message_id=message_id, text=text),
        surface,
    )
