"""What a chat app shows for a browser step waiting on the user, and telling a background run's user.

The API writes the ask (chat_ask_bubbles); a bot shows the card's bubbles as they are. A
todo's or a workflow's run has no client or bot following its chat, so its ask goes where its
approvals go (delivery/unwatched.py), and a reply there answers it (the hand-off's reply address).
"""

from app.constants.browser import (
    BROWSER_HANDOFF_PUSH_TITLE,
    BROWSER_HANDOFF_REPLY_PROMPT,
    BROWSER_LIVE_VIEW_LINE,
    BROWSER_LOGIN_SAVED_NOTE,
)
from app.constants.notifications import ProactiveMessageClass
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
)
from app.schemas.browser import BrowserHandoffSnapshot
from app.services.delivery.chat_channel import ChatChannel
from app.services.delivery.unwatched import waiting_channels
from app.services.notification_service import notification_service


def chat_ask_bubbles(handoff: BrowserHandoffSnapshot, live_view_url: str) -> list[str]:
    """Return the bubbles a chat app shows for this pending ask: the step, the live view, how to answer."""
    step = (
        f"{handoff.reason}\n{BROWSER_LOGIN_SAVED_NOTE}" if handoff.saves_login else handoff.reason
    )
    return [step, BROWSER_LIVE_VIEW_LINE.format(link=live_view_url), BROWSER_HANDOFF_REPLY_PROMPT]


async def notify_handoff_pending(
    user_id: str, handoff: BrowserHandoffSnapshot, chat: ChatChannel
) -> None:
    """Send the pending ask to the user's phone and chat app at once, quiet hours or not: it lapses in minutes."""
    await notification_service.notify(
        NotificationRequest(
            id=notification_id(user_id, "browser_handoff", handoff.handoff_id),
            user_id=user_id,
            source=NotificationSourceEnum.BACKGROUND_JOB,
            channels=waiting_channels(chat),
            content=NotificationContent(title=BROWSER_HANDOFF_PUSH_TITLE, body=handoff.reason),
            message="\n\n".join(handoff.chat_ask),
            message_class=ProactiveMessageClass.EXPIRING,
        )
    )
