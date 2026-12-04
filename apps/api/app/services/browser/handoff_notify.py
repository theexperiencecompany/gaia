"""What a chat app shows for a browser step waiting on the user, and telling a background run's user.

The API writes the ask (chat_ask_bubbles) for every chat app; a bot shows the card's bubbles
as they are. Where it is answered depends on the chat: a DM's reply reaches the run, a
group's ask goes to the requester's DM and sends them back to the group, and a todo's or a
workflow's run has no follower, so its ask goes where its approvals go (delivery/unwatched.py)
and is answered on the live page or in the run's chat in GAIA.
"""

from enum import StrEnum

from app.constants.browser import (
    BROWSER_HANDOFF_ANSWER_IN_CHAT_LINE,
    BROWSER_HANDOFF_ANSWER_IN_GROUP_PROMPT,
    BROWSER_HANDOFF_ANSWER_PROMPT,
    BROWSER_HANDOFF_DONE_IN_GROUP_PROMPT,
    BROWSER_HANDOFF_DONE_ON_PAGE_PROMPT,
    BROWSER_HANDOFF_DONE_PROMPT,
    BROWSER_HANDOFF_PUSH_TITLE,
    BROWSER_LIVE_VIEW_LINE,
    HandoffMode,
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


class AskedIn(StrEnum):
    """The chat app chat a hand-off's ask is shown in, which says where it is answered."""

    DM = "dm"
    GROUP = "group"
    #: A background run's chat, which nobody follows.
    UNWATCHED = "unwatched"


_FOLLOWED_PROMPTS: dict[tuple[AskedIn, HandoffMode], str] = {
    (AskedIn.DM, HandoffMode.TAKE_OVER): BROWSER_HANDOFF_DONE_PROMPT,
    (AskedIn.DM, HandoffMode.REPLY): BROWSER_HANDOFF_ANSWER_PROMPT,
    (AskedIn.GROUP, HandoffMode.TAKE_OVER): BROWSER_HANDOFF_DONE_IN_GROUP_PROMPT,
    (AskedIn.GROUP, HandoffMode.REPLY): BROWSER_HANDOFF_ANSWER_IN_GROUP_PROMPT,
}


def chat_ask_bubbles(
    handoff: BrowserHandoffSnapshot, conversation_id: str, asked_in: AskedIn
) -> list[str]:
    """Return the bubbles a chat app shows for this pending ask: the step, its live view, where it is answered."""
    step = f"{handoff.reason}\n{handoff.login_note}" if handoff.login_note else handoff.reason
    link = (
        [BROWSER_LIVE_VIEW_LINE.format(link=handoff.live_view_url)]
        if handoff.live_view_url is not None
        else []
    )
    if asked_in is not AskedIn.UNWATCHED:
        return [step, *link, _FOLLOWED_PROMPTS[asked_in, handoff.mode]]
    if not link:
        page = FILE_LINKS.conversation_page(conversation_id)
        return [step, BROWSER_HANDOFF_ANSWER_IN_CHAT_LINE.format(link=page)]
    return [step, *link, BROWSER_HANDOFF_DONE_ON_PAGE_PROMPT]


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
