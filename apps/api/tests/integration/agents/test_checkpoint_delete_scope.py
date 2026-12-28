"""Deleting a chat takes the checkpoint threads that chat owns, and nobody else's, against real Postgres."""

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
import pytest

from app.services import conversation_service
from app.services.conversation_service import delete_checkpoint_threads

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
async def manager(pg_checkpointer: AsyncPostgresSaver) -> AsyncIterator[None]:
    held = MagicMock(pool=pg_checkpointer.conn)
    held.get_checkpointer.return_value = pg_checkpointer
    with patch.object(
        conversation_service, "get_checkpointer_manager", AsyncMock(return_value=held)
    ):
        yield


async def _write(checkpointer: AsyncPostgresSaver, threads: list[str]) -> None:
    for thread in threads:
        await checkpointer.aput(
            {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}, empty_checkpoint(), {}, {}
        )


async def _kept(checkpointer: AsyncPostgresSaver, threads: list[str]) -> list[str]:
    return [
        thread
        for thread in threads
        if await checkpointer.aget_tuple({"configurable": {"thread_id": thread}}) is not None
    ]


def _threads_of(conversation: str) -> list[str]:
    return [
        conversation,
        f"executor_{conversation}",
        f"spawn_{conversation}_call_1",
        f"spawn_{conversation}_call_2",
        f"workflow_{conversation}",
        f"workflow_executor_{conversation}",
        f"workflow_spawn_{conversation}_call_1",
    ]


async def test_a_deleted_chat_takes_every_thread_it_owns(
    pg_checkpointer: AsyncPostgresSaver,
) -> None:
    mine, theirs = str(uuid4()), str(uuid4())
    await _write(pg_checkpointer, [*_threads_of(mine), *_threads_of(theirs)])

    assert await delete_checkpoint_threads([mine]) == len(_threads_of(mine))

    assert await _kept(pg_checkpointer, _threads_of(mine)) == []
    assert await _kept(pg_checkpointer, _threads_of(theirs)) == _threads_of(theirs)


@pytest.mark.parametrize("fragment", ["e", "-", "_", "%", "executor", "spawn", "call"])
async def test_an_id_that_is_part_of_other_threads_deletes_none_of_them(
    pg_checkpointer: AsyncPostgresSaver, fragment: str
) -> None:
    theirs = _threads_of(str(uuid4()))
    await _write(pg_checkpointer, theirs)

    assert await delete_checkpoint_threads([fragment]) == 0

    assert await _kept(pg_checkpointer, theirs) == theirs


async def test_part_of_a_real_id_deletes_none_of_its_threads(
    pg_checkpointer: AsyncPostgresSaver,
) -> None:
    conversation = str(uuid4())
    theirs = _threads_of(conversation)
    await _write(pg_checkpointer, theirs)

    assert await delete_checkpoint_threads([conversation[:8], conversation[-12:]]) == 0

    assert await _kept(pg_checkpointer, theirs) == theirs
