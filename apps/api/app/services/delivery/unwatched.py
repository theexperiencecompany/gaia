"""Reaching a user about something waiting in a conversation no client or bot follows.

GAIA's own work (a todo's run, a workflow) runs in a background conversation nobody
watches, and a bot chat no session follows any more (a /new, a merged DM, an unlink)
is watched by nobody either. What it needs from the user (an approval, a step in the
browser) goes to the one place its results go to: the phone or a chat app.
"""

from app.constants.chat import SourceCategory
from app.db.repositories.conversations import conversation_repository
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


async def is_app_chat(user_id: str, conversation_id: str) -> bool:
    """Return whether the conversation is a chat of GAIA's own apps, on the web, the desktop or the phone."""
    source = await conversation_repository.get_source(conversation_id, user_id=user_id)
    return SourceCategory.from_source(source) is SourceCategory.UI
