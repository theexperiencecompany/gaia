"""Temporary chats: which messages they take, how they end, and their deletion with every copy of what was said.

A chat that ends goes on only until its work is done. Its row is deleted last, so a deletion that
fails halfway is found again by the next run of the cron.
"""

from datetime import datetime

from app.agents.core.background.platform_chat import ProactiveMessage, post_to_platform_chat
from app.constants.chat import (
    TEMPORARY_CHAT_BATCH,
    TEMPORARY_CHAT_IDLE,
    TEMPORARY_CHAT_ORIGIN,
    ConversationSource,
    TemporaryChat,
)
from app.constants.fixed_messages import TEMPORARY_CHAT_OVER
from app.constants.notifications import ProactiveMessageClass
from app.db.redis import redis_cache
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_temporary import OverChat, temporary_chat_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.notifications import notification_repository
from app.db.unit_of_work import unit_of_work
from app.models.bot_models import BotSessionDocument
from app.models.conversation_models import (
    ConversationActionResponse,
    DeleteAllConversationsResponse,
)
from app.models.user_models import AuthenticatedUser
from app.services.blob_store import delete_blobs_at
from app.services.conversation_service import (
    conversation_blob_urls,
    delete_all_conversations,
    delete_checkpoint_threads,
    delete_conversation,
)
from app.services.conversation_stop_service import stop_conversation
from app.services.delivery.chat_channel import ChatChannel
from app.services.links.service import revoke_conversation_links
from app.services.storage import delete_session_dir
from app.utils.auth_utils import require_owner
from app.utils.errors import NotATemporaryChatError, TemporaryChatEndedError
from shared.py.wide_events import log, spawn_logged_task

_KEYS_PER_SCAN = 500


async def refuse_unless_open(
    conversation_id: str, user_id: str, opens: TemporaryChat | None
) -> None:
    """Refuse a temporary chat's message when that chat has ended, or is one that is kept.

    A missing chat is fine for a message that opens one: it is about to be created.
    """
    meta: dict[str, object] = {"conversation_id": conversation_id}
    kind = await conversation_repository.temporary_kind(conversation_id, user_id=user_id)
    if kind is None:
        if await conversation_repository.exists(conversation_id, user_id=user_id):
            raise NotATemporaryChatError(message="This chat is not a temporary one", meta=meta)
        if opens is None:
            raise TemporaryChatEndedError(message="This temporary chat has ended", meta=meta)
    elif await temporary_chat_repository.has_ended(conversation_id, user_id=user_id):
        raise TemporaryChatEndedError(message="This temporary chat has ended", meta=meta)


async def end_temporary_chat(conversation_id: str, user_id: str) -> bool:
    """End the user's temporary chat and start deleting it; False when it is not one."""
    if not await temporary_chat_repository.end(conversation_id, user_id=user_id):
        return False
    spawn_logged_task(
        "temporary_chat_delete",
        _finish_ended(conversation_id, user_id),
        conversation_id=conversation_id,
    )
    return True


async def end_or_delete_conversation(
    conversation_id: str, user: AuthenticatedUser
) -> ConversationActionResponse:
    """Delete the conversation; a temporary one ends, and goes once its work is done."""
    if await end_temporary_chat(conversation_id, user.user_id):
        return ConversationActionResponse(
            message="Temporary chat ended", conversation_id=conversation_id
        )
    return await delete_conversation(conversation_id, user)


async def end_or_delete_all_conversations(
    user: AuthenticatedUser,
) -> DeleteAllConversationsResponse:
    """Delete every chat of the user's, ending the temporary ones."""
    for conversation_id in await temporary_chat_repository.ids_of(user.user_id):
        await end_temporary_chat(conversation_id, user.user_id)
    return await delete_all_conversations(user)


async def delete_over_temporary_chats(now: datetime) -> int:
    """End the chats left idle and delete every one that is over; return how many went."""
    await temporary_chat_repository.end_idle(now - TEMPORARY_CHAT_IDLE)
    deleted = 0
    for chat in await temporary_chat_repository.list_over(TEMPORARY_CHAT_BATCH):
        try:
            deleted += await _finish(chat)
        except Exception as error:  # one failing chat must not keep the rest
            log.error(
                "a temporary chat was not deleted; the next run tries again",
                conversation_id=chat.conversation_id,
                error_type=type(error).__name__,
                error=str(error),
            )
    return deleted


async def _finish_ended(conversation_id: str, user_id: str) -> None:
    chat = await temporary_chat_repository.over(conversation_id, user_id=user_id)
    if chat is not None:
        await _finish(chat)


async def _finish(chat: OverChat) -> bool:
    """Delete the chat unless it is still working; work waiting on its user, who left, is stopped."""
    if chat.awaits_approval:
        await stop_conversation(chat.conversation_id, chat.user_id)
    if chat.is_working:
        return False
    await _erase(chat.conversation_id, chat.user_id)
    return True


async def _erase(conversation_id: str, user_id: str) -> None:
    """Delete everything the chat left, its row last."""
    await revoke_conversation_links(user_id, conversation_id)
    await delete_blobs_at(user_id, await conversation_blob_urls(user_id, [conversation_id]))
    await delete_session_dir(user_id, conversation_id)
    await delete_checkpoint_threads([conversation_id])
    await _delete_live_copies(conversation_id)
    # Still bound to a chat app's thread: its user never left it, so they are told it is over.
    session = await bot_session_repository.get_by_conversation_id(conversation_id)
    await _delete_rows(conversation_id, user_id)
    if session is not None:
        await _say_it_is_over(user_id, conversation_id, session)


@unit_of_work
async def _delete_rows(conversation_id: str, user_id: str) -> None:
    """Delete the chat and its notifications, which outlive an ordinary one."""
    await notification_repository.delete_for_conversation(conversation_id, user_id=user_id)
    await conversation_repository.delete(conversation_id, user_id=user_id)


async def _say_it_is_over(user_id: str, conversation_id: str, session: BotSessionDocument) -> None:
    """Tell the user in the chat app that what they send next is kept as usual."""
    await post_to_platform_chat(
        user=await require_owner(user_id),
        channel=ChatChannel(
            source=ConversationSource(session.platform),
            platform_user_id=session.platform_user_id,
        ),
        message=ProactiveMessage(
            notice_id=f"temporary-over:{conversation_id}",
            text=TEMPORARY_CHAT_OVER,
            origin=TEMPORARY_CHAT_ORIGIN,
            message_class=ProactiveMessageClass.USER_TRIGGERED,
        ),
    )


async def _delete_live_copies(conversation_id: str) -> None:
    """Delete every Redis key naming the chat: its event stream, live cards and cached state."""
    client = redis_cache.client
    keys = [
        key async for key in client.scan_iter(match=f"*{conversation_id}*", count=_KEYS_PER_SCAN)
    ]
    if keys:
        await client.delete(*keys)
