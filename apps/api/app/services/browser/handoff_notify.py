"""Tell a user a background run's browser waits for them, on the chat app that reaches them.

A todo's or a workflow's run has no client or bot following its chat, so its hand-off
card is seen by nobody: the ask goes where its approvals go (delivery/unwatched.py),
with the live view link, and a reply there answers it (the hand-off's reply address).
"""

from app.constants.browser import BROWSER_HANDOFF_CHAT_MESSAGE, BROWSER_HANDOFF_PUSH_TITLE
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
)
from app.services.delivery.chat_channel import ChatChannel
from app.services.delivery.unwatched import waiting_channels
from app.services.notification_service import notification_service


async def notify_handoff_pending(
    user_id: str, handoff_id: str, reason: str, live_view_url: str, chat: ChatChannel
) -> None:
    """Send the waiting step and its live view to the user's phone and chat app, once per hand-off."""
    await notification_service.notify(
        NotificationRequest(
            id=notification_id(user_id, "browser_handoff", handoff_id),
            user_id=user_id,
            source=NotificationSourceEnum.BACKGROUND_JOB,
            channels=waiting_channels(chat),
            content=NotificationContent(title=BROWSER_HANDOFF_PUSH_TITLE, body=reason),
            message=BROWSER_HANDOFF_CHAT_MESSAGE.format(reason=reason, link=live_view_url),
        )
    )
