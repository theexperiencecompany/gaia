"""Telling a background run's user that its browser waits on them.

A todo's or a workflow's run has no client or bot following its chat, so its ask
goes where its approvals go (delivery/unwatched.py): the phone and the chat app
its results go to. A reply there reaches no background run, so the ask says
where it is answered: Done on the live page, or the run's chat in GAIA.
"""

from app.constants.browser import (
    BROWSER_HANDOFF_ANSWER_IN_CHAT_LINE,
    BROWSER_HANDOFF_DONE_ON_PAGE_PROMPT,
    BROWSER_HANDOFF_PUSH_TITLE,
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
from app.utils.artifact_utils import FILE_LINKS


def chat_ask_bubbles(handoff: BrowserHandoffSnapshot, conversation_id: str) -> list[str]:
    """Return the bubbles a chat app shows for this pending ask: the step, then where it is taken and settled."""
    step = (
        f"{handoff.reason}\n{BROWSER_LOGIN_SAVED_NOTE}" if handoff.saves_login else handoff.reason
    )
    if handoff.live_view_url is None:
        page = FILE_LINKS.conversation_page(conversation_id)
        return [step, BROWSER_HANDOFF_ANSWER_IN_CHAT_LINE.format(link=page)]
    return [
        step,
        BROWSER_LIVE_VIEW_LINE.format(link=handoff.live_view_url),
        BROWSER_HANDOFF_DONE_ON_PAGE_PROMPT,
    ]


async def notify_handoff_pending(
    user_id: str, handoff: BrowserHandoffSnapshot, chat: ChatChannel
) -> None:
    """Send the pending ask to the user's phone and chat app at once, quiet hours or not: it lapses unanswered."""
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
