import asyncio
from unittest.mock import patch

from pydantic import ValidationError
import pytest

from app.constants.chat import SYNC_MAX_CONVERSATIONS, SYNC_PAGE_READ_CONCURRENCY
from app.db.repositories.conversations import conversation_repository
from app.models.chat_models import BatchSyncRequest, ConversationSyncItem


def _items(count: int) -> list[ConversationSyncItem]:
    return [ConversationSyncItem(conversation_id=f"c{n}") for n in range(count)]


def test_a_sync_request_names_at_most_the_cap() -> None:
    BatchSyncRequest(conversations=_items(SYNC_MAX_CONVERSATIONS))
    with pytest.raises(ValidationError, match="at most"):
        BatchSyncRequest(conversations=_items(SYNC_MAX_CONVERSATIONS + 1))


async def test_a_sync_reads_only_so_many_conversation_pages_at_once() -> None:
    running = peak = 0

    async def read_page(head: object) -> object:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0)
        running -= 1
        return head

    heads = list(range(SYNC_PAGE_READ_CONCURRENCY * 3))
    with (
        patch.object(conversation_repository, "_read_heads", return_value=heads),
        patch.object(conversation_repository, "_with_page", side_effect=read_page),
    ):
        found = await conversation_repository.find_updated_since("u", _items(len(heads)))

    assert found == heads
    assert peak <= SYNC_PAGE_READ_CONCURRENCY
