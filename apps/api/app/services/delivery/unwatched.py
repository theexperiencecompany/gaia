"""Reaching a user about something waiting in a conversation no client or bot follows.

GAIA's own work (a todo's run, a workflow) runs in a background conversation nobody
watches. What it needs from the user (an approval, a step in the browser) goes to the
chat app its results go to, besides the phone's push.
"""

from app.constants.chat import SourceCategory
from app.constants.notifications import CHANNEL_TYPE_PUSH
from app.db.repositories.conversations import conversation_repository
from app.models.notification.notification_models import ChannelConfig
from app.services.delivery.chat_channel import ChatChannel, resolve_proactive_target


async def is_unwatched(user_id: str, conversation_id: str) -> bool:
    """Return whether the conversation is GAIA's own background work, which no client or bot follows."""
    source = await conversation_repository.get_source(conversation_id, user_id=user_id)
    return SourceCategory.from_source(source) is SourceCategory.BG


async def unwatched_chat(user_id: str, conversation_id: str) -> ChatChannel | None:
    """Return the chat app that reaches the user for a background conversation; None for one a client or bot follows."""
    if not await is_unwatched(user_id, conversation_id):
        return None
    target = await resolve_proactive_target(user_id)
    return target if isinstance(target, ChatChannel) else None


def waiting_channels(chat: ChatChannel | None) -> list[ChannelConfig]:
    """Return where a wait on the user is told: the phone's push, and the chat app when one reaches them."""
    channels = [ChannelConfig(channel_type=CHANNEL_TYPE_PUSH)]
    if chat is not None:
        channels.append(ChannelConfig(channel_type=chat.source.value))
    return channels
