"""An import from the paste to its result, on a real ARQ worker; only the memory engine is faked."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

from arq.connections import ArqRedis
from arq.worker import Function, Worker
import pytest

from app.constants.memory import (
    MEMORY_IMPORT_MAX_CHARS,
    MEMORY_IMPORT_PART_CHARS,
    MEMORY_IMPORT_TASK,
    MemoryImportStatus,
    MemorySourceType,
)
from app.memory.ingestion import RetainResult
from app.models.memory_models import ImportMemoriesRequest, MemoryImportResponse
from app.services.memory_import_service import get_memory_import, start_memory_import
from app.utils.errors import AppError
from app.worker import TASK_FUNCTIONS
from shared.py.analytics import UserId
from shared.py.analytics.catalog.memory import MemoryImported, MemoryImportSource
from tests.helpers import last_await

MODULE = "app.services.memory_import_service"
USER_ID = "507f1f77bcf86cd799439011"
OTHER_USER_ID = "507f1f77bcf86cd799439012"


@pytest.fixture
def retain() -> Iterator[AsyncMock]:
    users = {USER_ID: SimpleNamespace(name="Maya Fernandes")}
    with (
        patch(f"{MODULE}.memory_engine.retain", new_callable=AsyncMock) as retain,
        patch(f"{MODULE}.user_repository.get", AsyncMock(side_effect=users.get)),
        patch("app.workers.task_envelope.is_being_deleted", AsyncMock(return_value=False)),
    ):
        retain.return_value = RetainResult(new=2, updated=1, extended=1)
        yield retain


@pytest.fixture
def capture() -> Iterator[MagicMock]:
    with patch(f"{MODULE}.capture") as capture:
        yield capture


async def _start(content: str = "- You live in Lisbon") -> UUID:
    started = await start_memory_import(
        USER_ID, ImportMemoriesRequest(source=MemoryImportSource.CHATGPT, content=content)
    )
    assert started.status is MemoryImportStatus.RUNNING
    return started.import_id


async def _work(queue: ArqRedis) -> None:
    """Run what is queued, with the import registered as the app registers it."""
    registered = [
        task
        for task in TASK_FUNCTIONS
        if isinstance(task, Function) and task.name == MEMORY_IMPORT_TASK
    ]
    worker = Worker(
        functions=registered,
        redis_pool=queue,
        burst=True,
        handle_signals=False,
        poll_delay=0,
        keep_result=0,
    )
    # fakeredis has no INFO, which ARQ only reads to log the server version.
    with patch("arq.worker.log_redis_info", AsyncMock()):
        await worker.async_run()


async def test_a_pasted_list_is_saved_and_its_counts_reported(
    arq_queue: ArqRedis, retain: AsyncMock, capture: MagicMock
) -> None:
    import_id = await _start()
    assert (await get_memory_import(USER_ID, import_id)).status is MemoryImportStatus.RUNNING

    await _work(arq_queue)

    assert await get_memory_import(USER_ID, import_id) == MemoryImportResponse(
        import_id=import_id, status=MemoryImportStatus.DONE, added=2, updated=2
    )
    call = last_await(retain)
    assert call.args == (USER_ID, [{"role": "user", "content": "- You live in Lisbon"}])
    assert call.kwargs["source_type"] is MemorySourceType.MANUAL
    assert call.kwargs["user_name"] == "Maya Fernandes"
    assert "not a conversation" in call.kwargs["extraction_hints"]
    capture.assert_called_once_with(
        UserId(USER_ID),
        MemoryImported(source=MemoryImportSource.CHATGPT, added_count=2, updated_count=2),
    )


async def test_a_long_list_is_read_in_parts_with_no_line_lost(
    arq_queue: ArqRedis, retain: AsyncMock, capture: MagicMock
) -> None:
    lines = [f"- You visited town number {n} and liked it" for n in range(400)]
    import_id = await _start("\n".join(lines))

    await _work(arq_queue)

    retain.assert_awaited_once()
    call = last_await(retain)
    assert call.kwargs["read_apart"] is True
    parts = [message["content"] for message in call.args[1]]
    assert len(parts) > 1
    # Filled close to the import's own size, not one line each.
    assert MEMORY_IMPORT_PART_CHARS * 0.8 < max(map(len, parts)) <= MEMORY_IMPORT_PART_CHARS
    assert "\n".join(parts).splitlines() == lines
    done = await get_memory_import(USER_ID, import_id)
    assert (done.added, done.updated) == (2, 2)


async def test_an_import_the_model_could_not_read_ends_failed_and_is_not_counted(
    arq_queue: ArqRedis, retain: AsyncMock, capture: MagicMock
) -> None:
    retain.side_effect = RuntimeError("every provider failed")
    import_id = await _start()

    await _work(arq_queue)

    assert (await get_memory_import(USER_ID, import_id)).status is MemoryImportStatus.FAILED
    capture.assert_not_called()


async def test_an_import_skipped_for_an_account_being_deleted_ends_failed(
    arq_queue: ArqRedis, retain: AsyncMock, capture: MagicMock
) -> None:
    import_id = await _start()

    with patch("app.workers.task_envelope.is_being_deleted", AsyncMock(return_value=True)):
        await _work(arq_queue)

    assert (await get_memory_import(USER_ID, import_id)).status is MemoryImportStatus.FAILED
    retain.assert_not_awaited()


async def test_a_list_too_long_for_one_import_is_refused_with_what_to_do(
    arq_queue: ArqRedis,
) -> None:
    await _start("a" * MEMORY_IMPORT_MAX_CHARS)

    with pytest.raises(AppError) as refused:
        await _start("a" * (MEMORY_IMPORT_MAX_CHARS + 1))
    assert (refused.value.status_code, refused.value.message, refused.value.fix) == (
        422,
        "That list is too long to import in one go. Import it in two halves.",
        "Paste at most 60000 characters at a time",
    )
    assert await arq_queue.zcard("arq:queue") == 1


async def test_nobody_can_ask_about_another_persons_import(
    arq_queue: ArqRedis, retain: AsyncMock, capture: MagicMock
) -> None:
    import_id = await _start()

    for user_id, asked in ((OTHER_USER_ID, import_id), (USER_ID, uuid4())):
        with pytest.raises(AppError) as refused:
            await get_memory_import(user_id, asked)
        assert (refused.value.status_code, refused.value.message, refused.value.fix) == (
            404,
            "That import is no longer available",
            "Look through your memories, or import the list again",
        )


@pytest.mark.parametrize("content", ["", "  \n "])
def test_a_blank_list_is_refused(content: str) -> None:
    with pytest.raises(ValueError, match="content"):
        ImportMemoriesRequest(source=MemoryImportSource.OTHER, content=content)
