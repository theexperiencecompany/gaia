"""Telling a chat-app user about a browser step only they can take.

GAIA writes the ask from its facts (conversation/tell.py) for every chat app. Where it is
answered depends on the chat: a DM's reply reaches the run, a group's ask goes to the
requester's DM and sends them back to the group, and a todo's or a workflow's run has no
follower, so its ask is queued for the user's ask batch (hil/notify.py), which tells it with
the run's other asks, answered on the live page or in the run's chat in GAIA.
"""

from enum import StrEnum

from app.constants.browser import HandoffMode
from app.constants.chat import CONVERSATION_PATH
from app.constants.notifications import LinkPurpose, ProactiveMessageClass
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationSourceEnum,
    notification_id,
)
from app.models.tell_models import AskedWhere, BrowserAsk, Tell, TellLink
from app.schemas.browser import BrowserHandoffSnapshot
from app.services.conversation.tell import tell_user
from app.services.hil.notify import PendingHandoffAsk, queue_handoff_ask


class AskedIn(StrEnum):
    """The chat app chat a hand-off's ask is shown in, which says where it is answered."""

    DM = "dm"
    GROUP = "group"
    #: A background run's chat, which nobody follows.
    UNWATCHED = "unwatched"


_ANSWERED: dict[AskedIn, AskedWhere] = {
    AskedIn.DM: AskedWhere.REPLY_HERE,
    AskedIn.GROUP: AskedWhere.IN_THE_GROUP,
    # A reply in the chat app reaches no background run: its live page or its chat in GAIA does.
    AskedIn.UNWATCHED: AskedWhere.IN_GAIA,
}


async def tell_handoff_pending(
    user_id: str,
    conversation_id: str,
    handoff: BrowserHandoffSnapshot,
    asked_in: AskedIn,
    channels: tuple[ChannelConfig, ...],
) -> None:
    """Tell the user about the pending step at once, quiet hours or not: it lapses unanswered.

    A background run's step is queued for the ask batch instead, which tells it with the run's other asks.
    """
    ask = BrowserAsk(
        step=handoff.reason,
        mode=handoff.mode,
        saves_login=handoff.saves_login,
        answered=_ANSWERED[asked_in],
    )
    links = _links(handoff, conversation_id, asked_in)
    if asked_in is AskedIn.UNWATCHED:
        await queue_handoff_ask(
            user_id,
            handoff.handoff_id,
            PendingHandoffAsk(
                conversation_id=conversation_id, ask=ask, link=links[0] if links else None
            ),
        )
        return
    await tell_user(
        Tell(
            id=notification_id(user_id, "browser_handoff", handoff.handoff_id),
            user_id=user_id,
            conversation_id=conversation_id,
            facts=(ask,),
            links=links,
            source=NotificationSourceEnum.BACKGROUND_JOB,
            channels=channels,
            message_class=ProactiveMessageClass.EXPIRING,
        )
    )


def _links(
    handoff: BrowserHandoffSnapshot, conversation_id: str, asked_in: AskedIn
) -> tuple[TellLink, ...]:
    """Link the live browser to take the step in; a background run's reply-ask links its chat in GAIA instead."""
    if handoff.live_view_url is not None:
        return (TellLink(purpose=LinkPurpose.LIVE_BROWSER, url=handoff.live_view_url),)
    if asked_in is AskedIn.UNWATCHED and handoff.mode is HandoffMode.REPLY:
        page = CONVERSATION_PATH.format(conversation_id=conversation_id)
        return (TellLink(purpose=LinkPurpose.ANSWER_IN_CHAT, url=page),)
    return ()
