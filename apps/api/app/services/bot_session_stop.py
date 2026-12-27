"""A bot chat's /stop and /new: stop the session's conversation, and for /new start a fresh one.

Kept out of bot_service: the outbound delivery chain imports that module, and the
stop path imports the agent stack, which imports outbound delivery back.
"""

from typing import NamedTuple

from app.constants.chat import TemporaryChat
from app.db.repositories.bot_sessions import bot_session_repository
from app.models.user_models import AuthenticatedUser
from app.models.work_cancel_models import ConversationStopResponse, WorkCancelled
from app.services.bot_service import BotService
from app.services.conversation.temporary import end_temporary_chat
from app.services.conversation_stop_service import press_stop, stop_conversation


async def _session_conversation(
    platform: str,
    platform_user_id: str,
    channel_id: str | None,
    *,
    is_dm: bool,
) -> str | None:
    """Find the session's conversation id; None when the chat has no session yet."""
    session_key = BotService.build_session_key(
        platform, platform_user_id, None if is_dm else channel_id
    )
    current = await bot_session_repository.get_by_session_key(session_key)
    return None if current is None else current.conversation_id


async def stop_bot_session(
    platform: str,
    platform_user_id: str,
    channel_id: str | None,
    user: AuthenticatedUser,
    *,
    is_dm: bool = False,
) -> ConversationStopResponse:
    """Handle the user's /stop: stop everything the session's conversation runs, keep the session."""
    conversation_id = await _session_conversation(
        platform, platform_user_id, channel_id, is_dm=is_dm
    )
    if conversation_id is None:
        return ConversationStopResponse(work=WorkCancelled())
    return await press_stop(conversation_id, user.user_id)


class SessionReset(NamedTuple):
    """The fresh conversation of a session, and whether the one left was temporary and is being deleted."""

    conversation_id: str
    deleted_temporary: bool


async def reset_bot_session(
    platform: str,
    platform_user_id: str,
    channel_id: str | None,
    user: AuthenticatedUser,
    *,
    is_dm: bool = False,
    temporary: TemporaryChat | None = None,
) -> SessionReset:
    """Stop the session's conversation, then replace it with a fresh one, temporary when asked; a temporary one left is deleted."""
    conversation_id = await _session_conversation(
        platform, platform_user_id, channel_id, is_dm=is_dm
    )
    # Work left running in a conversation the user has left keeps reporting into it.
    # Not press_stop: /new is its own action, counted as bot:session_reset.
    if conversation_id is not None:
        await stop_conversation(conversation_id, user.user_id)
    fresh = await BotService.reset_session(
        platform, platform_user_id, channel_id, user, is_dm=is_dm, temporary=temporary
    )
    # Once the session has moved on, so nothing more is said in the chat being deleted.
    deleted = conversation_id is not None and await end_temporary_chat(
        conversation_id, user.user_id
    )
    return SessionReset(conversation_id=fresh, deleted_temporary=deleted)
