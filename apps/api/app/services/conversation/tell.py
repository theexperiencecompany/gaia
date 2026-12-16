"""The one way GAIA tells a user something on its own: code hands over facts, the comms voice writes it.

tell_queue.tell_user queues the write; this job writes the message from the facts and the
conversation they come from, then sends it through the one notify pipeline. The
writer never sees a URL: each link rides on the notification as a button, which every
surface attaches to the message. A write that fails is retried with backoff for a few
minutes. If it never succeeds the user gets nothing and the team is alerted: no
message is ever worded by code.
"""

from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationStatus,
)
from app.models.tell_models import Tell
from app.services.conversation.metrics import TellOutcome, count_tell
from app.services.conversation.tell_writer import report_tell_failed, write_tell
from app.services.notification.link_buttons import link_button
from app.services.notification_service import notification_service


class TellNotDelivered(Exception):
    """Every channel a written tell was routed to refused it."""


async def write_and_send(tell: Tell) -> None:
    """Write the message from the facts and send it with its links as buttons; raise when the write fails.

    Counted by what delivery did: reached the user, held for quiet hours, or refused everywhere.
    """
    written = await write_tell(tell)
    notified = await notification_service.notify(
        NotificationRequest(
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
            ),
            details=tell.details,
            message=written.message,
            message_class=tell.message_class,
        )
    )
    channels = notified.record.channels
    if any(channel.reached_user for channel in channels):
        count_tell(TellOutcome.SENT)
    elif any(channel.status is NotificationStatus.PENDING for channel in channels):
        count_tell(TellOutcome.HELD)
    else:
        # A retry cannot help: each channel already claimed this notification id.
        report_tell_failed(tell, TellNotDelivered(", ".join(c.channel_type for c in channels)))
