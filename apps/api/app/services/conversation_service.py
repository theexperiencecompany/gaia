import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import NamedTuple, cast
from uuid import uuid4

from fastapi import HTTPException, status
from psycopg_pool import AsyncConnectionPool

from app.agents.core.graph_builder.checkpointer_manager import get_checkpointer_manager
from app.constants.chat import TEMPORARY_CHAT_TITLE, ConversationSource, TemporaryChat
from app.constants.error_codes import CONVERSATION_NOT_FOUND
from app.constants.log_tags import LogTag
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.files import file_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.chat_models import (
    BatchSyncRequest,
    ConversationModel,
    SystemPurpose,
)
from app.models.conversation_log_models import Entry
from app.models.conversation_models import (
    BatchSyncResponse,
    ConversationActionResponse,
    ConversationDocument,
    ConversationEntriesPage,
    ConversationListResponse,
    ConversationSyncRow,
    CreateConversationResponse,
    DeleteAllConversationsResponse,
    LoadedConversation,
    LogPage,
    PinMessageResponse,
    PinnedMessagesResponse,
    StarConversationResponse,
    UpdateDescriptionResponse,
)
from app.models.user_models import AuthenticatedUser
from app.services.analytics_service import capture
from app.services.blob_store import delete_blobs_at
from app.services.conversation.log import Accepted, accept, deliver_appended
from app.services.conversation.phone_ring import refresh_badge
from app.services.conversation.ports import Appended, RuntimePorts
from app.services.conversation.screen_patches import ScreenTracker
from app.services.conversation.shown_links import shown_items
from app.services.links.service import revoke_conversation_links
from app.services.storage import JuiceFSUnavailable, delete_session_dir
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.chat import (
    ChatConversationCreated,
    ChatConversationDeleted,
    ChatConversationRenamed,
    ChatConversationStarred,
    ChatMessagePinned,
    ChatMessageUnpinned,
)
from shared.py.wide_events import log

NOT_AUTHENTICATED = "Not authenticated"
CONVERSATION_NOT_OWNED = "Conversation not found or does not belong to the user"


async def require_owned_conversation(conversation_id: str, user_id: str) -> None:
    """404 unless the user owns the conversation; a foreign one answers exactly like a missing one."""
    if not await conversation_repository.exists(conversation_id, user_id=user_id):
        raise AppError(
            message="Conversation not found",
            status_code=status.HTTP_404_NOT_FOUND,
            code=CONVERSATION_NOT_FOUND,
        )


def _like_escape(value: str) -> str:
    """Escape LIKE wildcards so a conversation_id matches literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


#: The checkpoint threads whose id contains any of the given ones.
_THREADS_NAMING_ANY = "SELECT DISTINCT thread_id FROM checkpoints WHERE thread_id LIKE ANY(%s)"


async def delete_checkpoint_threads(conversation_ids: Sequence[str]) -> int:
    """Delete the LangGraph checkpoint threads the conversations own; return how many there were.

    A conversation owns its base thread plus derived ones that embed its id
    (executor_<conv>, workflow_<conv>, etc.); rather than enumerate the dynamic prefixes,
    this matches every thread whose id contains a conversation id, in one scan for them all.
    """
    if not conversation_ids:
        return 0
    manager = await get_checkpointer_manager()
    checkpointer = manager.get_checkpointer()
    # `CheckpointerManager.pool` is populated by `setup()` before the provider
    # resolves; get_checkpointer() above already asserts the manager is ready.
    pool = cast(AsyncConnectionPool, manager.pool)
    async with pool.connection() as conn, conn.cursor() as cur:
        await cur.execute(
            _THREADS_NAMING_ANY,
            ([f"%{_like_escape(conversation_id)}%" for conversation_id in conversation_ids],),
        )
        thread_ids = [row[0] for row in await cur.fetchall()]
    for thread_id in thread_ids:
        await checkpointer.adelete_thread(thread_id)
    return len(thread_ids)


async def _cleanup_checkpoint_threads(conversation_id: str) -> None:
    """Best-effort wrapper around delete_checkpoint_threads for delete paths.

    Mirrors the session-dir cleanup contract: a failure is logged and swallowed
    so a Postgres hiccup never fails an already-committed conversation delete;
    the nightly orphan sweep cleans up anything left behind.
    """
    try:
        await delete_checkpoint_threads([conversation_id])
    except Exception as e:
        log.warning(
            f"{LogTag.AGENT} checkpoint thread cleanup failed", conv=conversation_id, error=str(e)
        )


async def conversation_blob_urls(user_id: str, conversation_ids: Sequence[str]) -> set[str]:
    """Return where the files uploaded into the conversations, and the images made in them, are stored."""
    return {
        *await file_repository.urls_in_conversations(user_id, conversation_ids),
        *await conversation_repository.image_urls_for_user(user_id, conversation_ids),
    }


async def _delete_blobs(user_id: str, urls: set[str]) -> None:
    """Delete the files of conversations already deleted; one that stays is logged, never raised."""
    try:
        await delete_blobs_at(user_id, urls)
    except Exception as e:
        log.error(
            "[conversation] stored files of a deleted chat remain",
            files=len(urls),
            error=str(e),
            error_type=type(e).__name__,
        )


@unit_of_work
async def create_conversation_service(
    conversation: ConversationModel,
    user: AuthenticatedUser,
    *,
    artifacts_unseeded: bool = False,
    connected_app_grant_id: str | None = None,
    temporary: TemporaryChat | None = None,
) -> CreateConversationResponse:
    user_id = user.user_id

    created_at = datetime.now(UTC)
    document = ConversationDocument(
        user_id=user_id,
        conversation_id=conversation.conversation_id,
        description=TEMPORARY_CHAT_TITLE if temporary else conversation.description,
        system_purpose=conversation.system_purpose,
        is_unread=conversation.is_unread,
        is_onboarding_demo=conversation.is_onboarding_demo,
        source=conversation.source,
        createdAt=created_at,
        artifacts_unseeded=artifacts_unseeded,
        connected_app_grant_id=connected_app_grant_id,
        temporary=temporary,
    )

    async def captured() -> None:
        capture(
            UserId(user_id),
            ChatConversationCreated(
                is_system_generated=document.is_system_generated,
                is_onboarding_demo=document.is_onboarding_demo,
                is_temporary=temporary is not None,
                uses_memory=temporary is TemporaryChat.WITH_MEMORY if temporary else None,
            ),
        )

    # Counted once the create commits: a bot's racing first message discards its own.
    uow = current_unit()
    await conversation_repository.create(document)
    uow.after_commit(captured)

    return CreateConversationResponse(
        conversation_id=conversation.conversation_id,
        user_id=user_id,
        createdAt=created_at,
        detail="Conversation created successfully",
    )


async def get_conversations(
    user: AuthenticatedUser, page: int = 1, limit: int = 10
) -> ConversationListResponse:
    """Fetch paginated conversations for the authenticated user, starred first.

    Bot-originated conversations are excluded from the web list (reachable by
    direct URL); the repository applies that source filter.
    """
    user_id = user.user_id
    skip = (page - 1) * limit

    starred, non_starred, non_starred_count = await asyncio.gather(
        conversation_repository.list_starred_summaries(user_id),
        conversation_repository.list_active_summaries(user_id, skip=skip, limit=limit),
        conversation_repository.count_active(user_id),
    )

    total_pages = ((non_starred_count + limit - 1) // limit) if non_starred_count > 0 else 1

    return ConversationListResponse(
        conversations=[*starred, *non_starred],
        total=len(starred) + non_starred_count,
        page=page,
        limit=limit,
        total_pages=total_pages,
    )


async def _screen(user_id: str, conversation_id: str, page: LogPage) -> ConversationEntriesPage:
    """Return the screen the log page projects to, running work showing the cards it has published."""
    tracker = await ScreenTracker.load(conversation_id, page.entries)
    return ConversationEntriesPage(
        items=await shown_items(user_id, tracker.items),
        state=page.state,
        has_older=page.has_older,
        cursor=page.cursor,
    )


async def get_conversation(conversation_id: str, user: AuthenticatedUser) -> LoadedConversation:
    """Fetch a conversation with the newest page of its log."""
    user_id = user.user_id
    document = await conversation_repository.get(conversation_id, user_id=user_id)
    if document is None:
        raise HTTPException(
            status_code=404,
            detail=CONVERSATION_NOT_OWNED,
        )
    fields = dict(document)
    del fields["entries"]
    screen = await _screen(user_id, conversation_id, document)
    return LoadedConversation.model_validate({**fields, **dict(screen)})


async def get_entries_before(
    conversation_id: str, user: AuthenticatedUser, *, before_seq: int, limit: int
) -> ConversationEntriesPage:
    """Return the page of the conversation's entries before before_seq, for a client loading older history."""
    page = await conversation_repository.read_entries_before(
        conversation_id, user_id=user.user_id, before_seq=before_seq, limit=limit
    )
    if page is None:
        raise HTTPException(
            status_code=404,
            detail=CONVERSATION_NOT_OWNED,
        )
    return await _screen(user.user_id, conversation_id, page)


async def star_conversation(
    conversation_id: str, starred: bool, user: AuthenticatedUser
) -> StarConversationResponse:
    """Star or unstar a conversation."""
    user_id = user.user_id
    updated = await conversation_repository.set_starred(
        conversation_id, user_id=user_id, starred=starred
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Conversation not found or update failed")
    # Called from the endpoint today, but attributed explicitly so a future
    # worker/bot caller is covered without relying on a request context.
    capture(
        UserId(user_id),
        ChatConversationStarred(starred=starred, conversation_id=conversation_id),
    )
    return StarConversationResponse(message="Conversation updated successfully", starred=starred)


async def delete_all_conversations(user: AuthenticatedUser) -> DeleteAllConversationsResponse:
    """Delete all conversations for the authenticated user."""
    user_id = user.user_id
    # The repository returns the deleted ids so their (non-user-scoped) checkpoint
    # threads can be cleaned up afterwards.
    chat_ids = await conversation_repository.chat_ids_for_user(user_id)
    if not chat_ids:
        raise HTTPException(status_code=404, detail="No conversations found for the user")

    # Deleting the rows cascades the artifacts the links name, so the links go first.
    for conversation_id in chat_ids:
        await revoke_conversation_links(user_id, conversation_id)
    # Read first: the rows naming the files go with the conversations.
    files = await conversation_blob_urls(user_id, chat_ids)
    conversation_ids = await conversation_repository.delete_all_chats_for_user(user_id)
    await _delete_blobs(user_id, files)

    for conversation_id in conversation_ids:
        await _cleanup_conversation_storage(user_id, conversation_id)

    capture(UserId(user_id), ChatConversationDeleted(count=len(conversation_ids)))
    return DeleteAllConversationsResponse(message="All conversations deleted successfully")


async def delete_conversation(
    conversation_id: str, user: AuthenticatedUser
) -> ConversationActionResponse:
    """Delete a specific conversation by ID."""
    user_id = user.user_id
    # Deleting the row cascades the artifacts the links name, so the links go first.
    await revoke_conversation_links(user_id, conversation_id)
    # Read first: the rows naming the files go with the conversation.
    files = await conversation_blob_urls(user_id, [conversation_id])
    deleted = await conversation_repository.delete(conversation_id, user_id=user_id)

    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=CONVERSATION_NOT_OWNED,
        )

    await _delete_blobs(user_id, files)
    await _cleanup_conversation_storage(user_id, conversation_id)

    capture(UserId(user_id), ChatConversationDeleted(conversation_id=conversation_id))
    return ConversationActionResponse(
        message="Conversation deleted successfully",
        conversation_id=conversation_id,
    )


async def _cleanup_conversation_storage(user_id: str, conversation_id: str) -> None:
    """Delete what outlives a deleted conversation's rows (its artifacts, bot sessions and question waits went with them).

    The files and checkpoints are best-effort, with the ARQ prune task and the nightly
    checkpoint sweep as backstops."""
    if user_id:
        try:
            await delete_session_dir(user_id, conversation_id)
        except JuiceFSUnavailable as e:
            log.warning("[conversation] juicefs cleanup skipped", error=str(e))
        except Exception as e:
            log.warning("[conversation] session dir cleanup failed", error=str(e))

    await _cleanup_checkpoint_threads(conversation_id)


async def get_or_create_todo_conversation(user_id: str, todo_id: str, title: str) -> str:
    """Return the id of a tracked todo's chat, creating it on first use.

    The chat is where the todo's runs execute and what its "Open chat" shows; it
    is never listed (see the repository's _listed). A racing second create loses
    on the unique (user_id, todo_id) index and reads the winner's chat instead.
    """
    if existing := await conversation_repository.find_todo_conversation_id(user_id, todo_id):
        return existing
    document = ConversationDocument(
        user_id=user_id,
        conversation_id=str(uuid4()),
        description=title,
        todo_id=todo_id,
        source=ConversationSource.BACKGROUND,
        createdAt=datetime.now(UTC),
    )
    if await conversation_repository.try_create(document):
        return document.conversation_id
    winner = await conversation_repository.find_todo_conversation_id(user_id, todo_id)
    if winner is None:
        raise RuntimeError(
            f"the chat of todo {todo_id} was claimed by a concurrent create but cannot be read"
        )
    return winner


async def delete_todo_conversations(user_id: str, todo_ids: list[str]) -> None:
    """Delete the chats of deleted tracked todos, with the storage each one left behind."""
    for todo_id in todo_ids:
        if chat_id := await conversation_repository.find_todo_conversation_id(user_id, todo_id):
            await revoke_conversation_links(user_id, chat_id)
    for conversation_id in await conversation_repository.delete_for_todos(user_id, todo_ids):
        await _cleanup_conversation_storage(user_id, conversation_id)


async def pin_message(
    conversation_id: str, message_id: str, pinned: bool, user: AuthenticatedUser
) -> PinMessageResponse:
    """Pin or unpin a message within a conversation."""
    user_id = user.user_id
    if not await conversation_repository.exists(conversation_id, user_id=user_id):
        raise HTTPException(status_code=404, detail="Conversation not found")

    if not await conversation_log_repository.set_pinned(
        conversation_id, user_id=user_id, message_id=message_id, pinned=pinned
    ):
        raise HTTPException(status_code=404, detail="Message not found in conversation")

    capture(UserId(user_id), ChatMessagePinned() if pinned else ChatMessageUnpinned())
    response_message = (
        f"Message with ID {message_id} pinned successfully"
        if pinned
        else f"Message with ID {message_id} unpinned successfully"
    )
    return PinMessageResponse(message=response_message, pinned=pinned)


async def get_starred_messages(user: AuthenticatedUser) -> PinnedMessagesResponse:
    """Fetch all pinned messages across all conversations for the authenticated user."""
    user_id = user.user_id
    pinned = await conversation_repository.list_pinned_messages(user_id)
    shown = await shown_items(user_id, [hit.item for hit in pinned])
    return PinnedMessagesResponse(
        results=[
            hit.model_copy(update={"item": item}) for hit, item in zip(pinned, shown, strict=True)
        ]
    )


class SystemChat(NamedTuple):
    """The system conversation an entry belongs in: its owner, title and purpose, and its id once it exists."""

    user_id: str
    description: str
    purpose: SystemPurpose
    existing: str | None
    workflow_id: str | None = None


class OpenedConversation(NamedTuple):
    """A system conversation and the entry just logged in it."""

    conversation_id: str
    accepted: Accepted


async def log_in_system_conversation(
    ports: RuntimePorts, chat: SystemChat, entry: Entry
) -> OpenedConversation:
    """Log entry in the chat's conversation, or create it with entry as its first.

    The head and its first entry commit together, so no system conversation is ever empty;
    a new one is bound to the chat's workflow when it names one.
    """
    if chat.existing is not None:
        accepted = await accept(ports, chat.existing, chat.user_id, entry)
        return OpenedConversation(chat.existing, accepted)
    conversation_id = str(uuid4())
    document = ConversationDocument(
        user_id=chat.user_id,
        conversation_id=conversation_id,
        description=chat.description,
        system_purpose=chat.purpose,
        is_unread=True,
        source=ConversationSource.WORKFLOW_SYSTEM,
        createdAt=datetime.now(UTC),
    )
    appended = await _open_with_first_entry(ports, document, entry, chat.workflow_id)
    capture(
        UserId(chat.user_id),
        ChatConversationCreated(is_system_generated=True, system_purpose=chat.purpose.value),
    )
    accepted = await deliver_appended(ports, conversation_id, chat.user_id, appended)
    return OpenedConversation(conversation_id=conversation_id, accepted=accepted)


@unit_of_work
async def _open_with_first_entry(
    ports: RuntimePorts, document: ConversationDocument, first: Entry, workflow_id: str | None
) -> Appended:
    await conversation_repository.create(document)
    if workflow_id is not None:
        await conversation_repository.set_workflow_binding(
            document.conversation_id, user_id=document.user_id, workflow_id=workflow_id
        )
    return await ports.log.append(document.conversation_id, document.user_id, first)


async def update_conversation_description(
    conversation_id: str, description: str, user: AuthenticatedUser
) -> UpdateDescriptionResponse:
    """Update the description of a specific conversation."""
    user_id = user.user_id
    updated = await conversation_repository.set_description(
        conversation_id, user_id=user_id, description=description
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found or description not updated",
        )

    # Also the auto-title path: the chat stream's background description task
    # calls this outside a request, so capture with the explicit user id.
    if user_id:
        capture(UserId(user_id), ChatConversationRenamed(conversation_id=conversation_id))

    return UpdateDescriptionResponse(
        message="Conversation description updated successfully",
        conversation_id=conversation_id,
        description=description,
    )


async def mark_conversation_as_read(
    conversation_id: str, user: AuthenticatedUser
) -> ConversationActionResponse:
    """Mark a conversation as read, and take it off the count on the user's app icon."""
    user_id = user.user_id
    if await conversation_repository.mark_read(conversation_id, user_id=user_id):
        await refresh_badge(user_id)
    return ConversationActionResponse(
        message="Conversation marked as read",
        conversation_id=conversation_id,
    )


async def mark_conversation_as_unread(
    conversation_id: str, user: AuthenticatedUser
) -> ConversationActionResponse:
    user_id = user.user_id

    updated = await conversation_repository.mark_unread(conversation_id, user_id=user_id)
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found or update failed",
        )
    await refresh_badge(user_id)
    return ConversationActionResponse(
        message="Conversation marked as unread",
        conversation_id=conversation_id,
    )


async def batch_sync_conversations(
    request: BatchSyncRequest, user: AuthenticatedUser
) -> BatchSyncResponse:
    """Return only conversations updated since the client's last-seen timestamp."""
    user_id = user.user_id

    if not request.conversations:
        return BatchSyncResponse()

    requested = [item.conversation_id for item in request.conversations]
    documents, owned = await asyncio.gather(
        conversation_repository.find_updated_since(user_id, request.conversations),
        conversation_repository.owned_ids(user_id, requested),
    )

    rows: list[ConversationSyncRow] = []
    for document in documents:
        screen = await _screen(user_id, document.conversation_id, document)
        rows.append(
            ConversationSyncRow(
                conversation_id=document.conversation_id,
                description=document.description,
                starred=document.starred,
                system_purpose=document.system_purpose,
                is_unread=document.is_unread,
                createdAt=document.createdAt,
                updatedAt=document.updatedAt,
                items=screen.items,
                state=screen.state,
                has_older=screen.has_older,
                cursor=screen.cursor,
                artifacts=document.artifacts,
                awaiting_approval=document.awaiting_approval,
                todo_id=document.todo_id,
                source=document.source,
                listed=document.listed,
            )
        )

    return BatchSyncResponse(
        conversations=rows,
        missing=[cid for cid in requested if cid not in owned],
    )
