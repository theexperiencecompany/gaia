"""What a chat app shows for a browser step waiting on the user, and telling a background run's user.

The API writes the ask (chat_ask_bubbles) for a chat a bot follows; the bot shows the card's
bubbles as they are. Where it is answered depends on the chat: a DM's reply reaches the run
and a group's ask goes to the requester's DM and sends them back to the group. A todo's or a
workflow's run has no follower: its step is queued for the user's ask batch (hil/notify.py),
which sends it with the run's other asks as one message with the live browser's link.
"""

from enum import StrEnum

from app.constants.browser import (
    BROWSER_HANDOFF_ANSWER_IN_GROUP_PROMPT,
    BROWSER_HANDOFF_ANSWER_PROMPT,
    BROWSER_HANDOFF_DONE_IN_GROUP_PROMPT,
    BROWSER_HANDOFF_DONE_PROMPT,
    BROWSER_LIVE_VIEW_LINE,
    HandoffMode,
)
from app.constants.notifications import ASK_BROWSER_LINK_LABEL, ASK_CHAT_LINK_LABEL
from app.schemas.browser import BrowserHandoffSnapshot
from app.services.hil.notify import PendingHandoffAsk, queue_handoff_ask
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


def chat_ask_bubbles(handoff: BrowserHandoffSnapshot, asked_in: AskedIn) -> list[str]:
    """Return the bubbles a followed chat shows for this pending ask: the step, its live view, where it is answered.

    A background run's chat has none: its ask is queued for the ask batch instead.
    """
    if asked_in is AskedIn.UNWATCHED:
        return []
    step = f"{handoff.reason}\n{handoff.login_note}" if handoff.login_note else handoff.reason
    link = (
        [BROWSER_LIVE_VIEW_LINE.format(link=handoff.live_view_url)]
        if handoff.live_view_url is not None
        else []
    )
    return [step, *link, _FOLLOWED_PROMPTS[asked_in, handoff.mode]]


async def queue_handoff_pending(
    user_id: str, conversation_id: str, handoff: BrowserHandoffSnapshot
) -> None:
    """Queue a background run's ask for the user's ask batch, which sends it with their other asks."""
    label, url = (
        (ASK_BROWSER_LINK_LABEL, handoff.live_view_url)
        if handoff.live_view_url is not None
        else (ASK_CHAT_LINK_LABEL, FILE_LINKS.conversation_page(conversation_id))
    )
    await queue_handoff_ask(
        user_id,
        handoff.handoff_id,
        PendingHandoffAsk(
            conversation_id=conversation_id, text=handoff.reason, link_label=label, link_url=url
        ),
    )
