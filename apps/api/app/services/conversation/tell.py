"""The one way GAIA tells a user something on its own: code hands over facts, and the message is worded from them.

tell_queue.tell_user queues the message; this job words it and sends it through the one
notify pipeline. A fixed event (overdue task, paused task, lost sign-in, a limit) gets
its one fixed text from app.constants.fixed_messages; anything whose content varies is
written by the comms voice from the facts and the conversation they come from. Each link
rides on the notification as a button. A write that fails is retried with backoff for a
few minutes; if it never succeeds the user gets nothing and the team is alerted.
"""

from app.db.repositories.notifications import notification_repository
from app.models.notification.notification_models import NotificationContent, NotificationRequest
from app.models.tell_models import Tell, WrittenTell
from app.services.conversation.fixed_text import fallback_message, fixed_message
from app.services.conversation.metrics import TellOutcome, count_tell
from app.services.conversation.tell_writer import report_tell_failed, write_tell
from app.services.notification.link_buttons import link_button
from app.services.notification_service import notification_service
from app.services.tasks.ask_buttons import answer_buttons


class TellNotDelivered(Exception):
    """Every channel a written tell was routed to refused it."""


async def write_and_send(tell: Tell, *, fallback: bool = False) -> TellOutcome:
    """Word the message (a fixed event's fixed text, else GAIA's writer) and send it with its links as buttons.

    A retry resumes the notification an earlier attempt stored instead of wording it again.
    Raises when the write fails. Counted and returned by what delivery did: reached the user,
    held for quiet hours, or refused everywhere (terminal: each channel already claimed the id).
    With fallback, the asks go in their own words instead of the writer's.
    """
    own_words = fallback_message(tell.facts) if fallback else None
    if fallback and own_words is None:
        return TellOutcome.FAILED
    notified = await notification_service.notify(await _request(tell, own_words))
    channels = notified.record.channels
    if any(channel.reached_user for channel in channels):
        count_tell(TellOutcome.SENT)
        return TellOutcome.SENT
    if notified.held:
        count_tell(TellOutcome.HELD)
        return TellOutcome.HELD
    report_tell_failed(tell, TellNotDelivered(", ".join(c.channel_type for c in channels)))
    return TellOutcome.FAILED


async def _request(tell: Tell, own_words: WrittenTell | None) -> NotificationRequest:
    """Return the notification an earlier attempt stored, else one worded now."""
    stored = await notification_repository.get_for_user(tell.id, tell.user_id)
    if stored is not None:
        return stored.original_request
    written = own_words or fixed_message(tell.facts) or await write_tell(tell)
    return NotificationRequest(
        id=tell.id,
        user_id=tell.user_id,
        source=tell.source,
        type=tell.type,
        priority=tell.priority,
        channels=list(tell.channels),
        conversation_id=tell.conversation_id,
        content=NotificationContent(
            title=written.title,
            body=written.message,
            actions=[link_button(link) for link in tell.links] or None,
            answers=(
                await answer_buttons(tell.user_id, tell.asks_for_task, written.message)
                if tell.asks_for_task is not None
                else []
            ),
        ),
        details=tell.details,
        message=written.message,
        message_class=tell.message_class,
    )
