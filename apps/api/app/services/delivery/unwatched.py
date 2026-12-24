"""Reaching a user about something waiting in a conversation no client or bot follows.

GAIA's own work (a todo's run, a workflow) runs in a background conversation nobody
watches, and a bot chat no session follows any more (a /new, a merged DM, an unlink)
is watched by nobody either. What it needs from the user (an approval, a step in the
browser) goes to the one place its results go to: the phone or a chat app.
"""

from app.constants.chat import SourceCategory
from app.constants.notifications import NotificationChannel
from app.db.repositories.conversations import conversation_repository
from app.models.notification.notification_models import ChannelConfig
from app.services.conversation.bot_followers import followed_session
from app.services.delivery.chat_channel import ChatChannel, InApp, Phone, resolve_proactive_target


async def is_unwatched(user_id: str, conversation_id: str) -> bool:
    """Return whether no client or bot follows the conversation: GAIA's background work, or a bot chat no session follows."""
    source = await conversation_repository.get_source(conversation_id, user_id=user_id)
    category = SourceCategory.from_source(source)
    if category is SourceCategory.BG:
        return True
    return category is SourceCategory.BOT and await followed_session(conversation_id) is None


async def unwatched_place(user_id: str, conversation_id: str) -> ChatChannel | Phone | None:
    """Return the phone or chat app that reaches the user for a conversation nobody follows; None for one a client or bot follows."""
    if not await is_unwatched(user_id, conversation_id):
        return None
    target = await resolve_proactive_target(user_id)
    return None if isinstance(target, InApp) else target


async def waiting_channels(
    user_id: str, conversation_id: str, place: ChatChannel | Phone | None
) -> list[ChannelConfig]:
    """Return where an approval is told: the place that reaches the user, else the phone for a chat of GAIA's own apps.

    None for a chat a bot follows: its prompt is already there.
    """
    if place is not None:
        return [ChannelConfig(channel_type=place.channel)]
    source = await conversation_repository.get_source(conversation_id, user_id=user_id)
    if SourceCategory.from_source(source) is SourceCategory.BOT:
        return []
    return [ChannelConfig(channel_type=NotificationChannel.MOBILE)]
