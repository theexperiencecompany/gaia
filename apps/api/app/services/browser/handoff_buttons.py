"""A handoff decided by a button: the web card's, or the bot live-view page's.

Done is the user's word in the conversation, so it is sent there as their
message, and that message starts the executor's next run on the same browser.
Stop task is a Stop of the conversation, which releases the browser like any Stop.
"""

from app.constants.browser import BROWSER_HANDOFF_CARD_DECISION, HandoffDecision, HandoffStatus
from app.constants.log_tags import LogTag
from app.db.repositories.conversations import conversation_repository
from app.models.conversation_send_models import SendMessageRequest
from app.models.user_models import AuthenticatedUser
from app.services.analytics_service import capture
from app.services.browser.exceptions import BrowserHandoffNotOwned
from app.services.browser.live_code import revoke_handoff_live_code
from app.services.browser.native.handoff import handoff_session, settle_handoff
from app.services.browser.registry import get_session_entry
from app.services.conversation.mongo_log_base import not_found
from app.services.conversation.send import send_message
from app.services.conversation_stop_service import press_stop
from shared.py.analytics import UserId
from shared.py.analytics.catalog.browser import BrowserHandoffResolved
from shared.py.wide_events import log


async def decide_handoff_by_button(
    handoff_id: str, decision: HandoffDecision, user_id: str, message: str | None
) -> HandoffStatus | None:
    """Settle the browser's waiting handoff with the button's decision and act on it.

    Returns the status it settled with, None when no browser waits on that
    handoff any more; raises BrowserHandoffNotOwned for another user's handoff.
    """
    entry = await get_session_entry(handoff_session(handoff_id))
    if entry is None:
        return None
    if entry.owner != user_id:
        raise BrowserHandoffNotOwned("Not authorized to resolve this handoff")
    conversation_id = entry.conversation_id
    settled = await settle_handoff(conversation_id, handoff_id, decision)
    if settled is None:
        return None
    await revoke_handoff_live_code(handoff_id)
    note = (message or "").strip()
    log.info(f"{LogTag.BROWSER} Browser handoff decided", handoff_id=handoff_id, status=settled)
    capture(UserId(user_id), BrowserHandoffResolved(decision=decision.value, with_note=bool(note)))
    if decision is HandoffDecision.CANCEL:
        await press_stop(conversation_id, user_id)
        return settled
    surface = await conversation_repository.get_source(conversation_id, user_id=user_id)
    if surface is None:
        raise not_found(conversation_id)
    await send_message(
        conversation_id,
        AuthenticatedUser(user_id=user_id),
        SendMessageRequest(
            message_id=f"handoff:{handoff_id}",
            text=BROWSER_HANDOFF_CARD_DECISION.format(
                decision=f"{decision.value}: {note}" if note else decision.value
            ),
        ),
        surface,
    )
    return settled
