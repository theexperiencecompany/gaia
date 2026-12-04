"""Reaching a user about something waiting in a conversation no client or bot follows.

GAIA's own work (a todo's run, a workflow) runs in a background conversation nobody
watches, and a bot chat no session follows any more (a /new, a merged DM, an unlink)
is watched by nobody either. What it needs from the user (an approval, a step in the
browser) goes to the chat app its results go to, besides the phone's push.
"""

from app.constants.chat import ConversationSource, SourceCategory
from app.constants.notifications import CHANNEL_TYPE_PUSH
from app.db.repositories.conversations import conversation_repository
from app.models.notification.notification_models import ChannelConfig
from app.services.conversation.bot_followers import followed_session
from app.services.delivery.chat_channel import ChatChannel, resolve_proactive_target


async def unwatched_chat(user_id: str, conversation_id: str) -> ChatChannel | None:
    """Return the chat app that reaches the user for a conversation nobody follows; None for one a client or bot follows."""
    source = await conversation_repository.get_source(conversation_id, user_id=user_id)
    if not await _unfollowed(conversation_id, source):
        return None
    target = await resolve_proactive_target(user_id)
    return target if isinstance(target, ChatChannel) else None


async def _unfollowed(conversation_id: str, source: ConversationSource | None) -> bool:
    match SourceCategory.from_source(source):
        case SourceCategory.BG:
            return True
        case SourceCategory.BOT:
            return await followed_session(conversation_id) is None
        case _:
            return False


def waiting_channels(chat: ChatChannel | None) -> list[ChannelConfig]:
    """Return where a wait on the user is told: the phone's push, and the chat app when one reaches them."""
    channels = [ChannelConfig(channel_type=CHANNEL_TYPE_PUSH)]
    if chat is not None:
        channels.append(ChannelConfig(channel_type=chat.source.value))
    return channels
