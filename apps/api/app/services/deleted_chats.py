"""Delete what deleted chats kept outside their rows: their files, their folders and their agents' memory.

The transaction that deletes the rows owes this to the outbox (ConversationRepository), because
those rows held the only record of where the files are.
"""

import asyncio
from functools import partial

from app.db.repositories.conversations import conversation_repository
from app.models.outbox_models import DeletedChats
from app.services.blob_store import blob_store, delete_each
from app.services.browser.screenshots import delete_step_screenshots
from app.services.conversation_service import delete_checkpoint_threads
from app.services.storage import delete_session_dir


async def delete_leftovers(chats: DeletedChats) -> None:
    """Delete all of it, trying every part; raise while any stays. Safe to run twice.

    A chat opened again under its old id, from another tab, keeps its folder and its agents' memory.
    """
    reopened = await conversation_repository.owners_of(chats.conversation_ids)
    gone = [chat for chat in chats.conversation_ids if chat not in reopened]
    ended = await asyncio.gather(
        blob_store().delete_urls(chats.user_id, chats.urls),
        delete_step_screenshots(chats.urls),
        delete_each(gone, partial(delete_session_dir, chats.user_id)),
        delete_checkpoint_threads(gone),
        return_exceptions=True,
    )
    failures = [error for error in ended if isinstance(error, Exception)]
    if failures:
        raise ExceptionGroup("Deleted chats left something behind", failures)
