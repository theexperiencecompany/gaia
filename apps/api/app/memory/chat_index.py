"""Keep past chats searchable: the conversation log is the record, its passages an index built from it.

Each conversation remembers how far its log is indexed and up to where the user had it
forgotten. A reply that settles, a turn that failed, a chat older than memory and a new embedding
model are then one job: index what is not indexed yet. What was forgotten is never read again,
so no rebuild brings it back.
"""

import asyncio

from app.constants.memory import CHAT_INDEX_CONCURRENCY, CHAT_INDEX_PAGE
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.vector import memory_chats
from app.db.vector.memory_chats import IndexedPassage, UnindexedChat
from app.embeddings.engine import active_model, embed_batch
from app.memory.passages import passages
from app.memory.user_time import resolve_user_timezone
from shared.py.wide_events import log


async def index_chat(conversation_id: str, user_id: str) -> int:
    """Index what a conversation gained since last time; return how many passages were written."""
    chat = await memory_chats.unindexed(conversation_id, user_id, active_model().name)
    return await _index(chat) if chat else 0


async def index_missing_chats(user_id: str | None = None) -> int:
    """Index every conversation, of one user or all, whose log is ahead of its index.

    Returns how many passages were written.

    A conversation that fails is logged and skipped, and is still behind for the next run.
    """
    model, slots = active_model().name, asyncio.Semaphore(CHAT_INDEX_CONCURRENCY)
    written, after = 0, ""
    while page := await memory_chats.unindexed_chats(
        model, after=after, limit=CHAT_INDEX_PAGE, user_id=user_id
    ):
        written += sum(await asyncio.gather(*(_index_or_log(chat, slots) for chat in page)))
        after = page[-1].conversation_id
    return written


async def _index_or_log(chat: UnindexedChat, slots: asyncio.Semaphore) -> int:
    async with slots:
        try:
            return await _index(chat)
        except Exception as error:  # one conversation must not hold up the rest
            log.error(
                "memory chat index failed",
                conversation_id=chat.conversation_id,
                error=str(error),
                error_type=type(error).__name__,
            )
            return 0


async def _index(chat: UnindexedChat) -> int:
    entries = await conversation_log_repository.read_log(
        chat.conversation_id,
        user_id=chat.user_id,
        after_seq=chat.read_after,
        through_seq=chat.log_head,
    )
    found = list(passages(entries or []))
    vectors = await embed_batch([passage.content for passage in found]) if found else []
    zone = await resolve_user_timezone(chat.user_id)
    await memory_chats.store(
        chat,
        active_model().name,
        [
            IndexedPassage(passage=passage, said_at=zone.localize(passage.at), embedding=vector)
            for passage, vector in zip(found, vectors, strict=True)
        ],
    )
    return len(found)
