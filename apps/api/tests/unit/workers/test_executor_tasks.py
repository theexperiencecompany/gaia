"""continue_executor_run: a run paused at its time slot resumes here, or waits its turn, or ends failed."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.agents.core.background.executor_runner import RunCut
from app.constants.cache import EXECUTOR_CONTINUE_BACKOFF
from app.models.agent_config import ExecutorRunItem
from app.workers.tasks import executor_tasks
from app.workers.tasks.executor_tasks import continue_executor_run

pytestmark = pytest.mark.unit

ITEM: ExecutorRunItem = {
    "task": "triage the inbox",
    "task_id": "task-1",
    "configurable": {"user_id": "user-1"},
    "resumes": True,
    "paused_stream_id": "queued_s1",
}


@pytest.fixture(autouse=True)
def work_open() -> Iterator[AsyncMock]:
    """Report the paused run's work still open once its continuation holds the chat."""
    with patch.object(executor_tasks, "paused_work_open", AsyncMock(return_value=True)) as is_open:
        yield is_open


async def test_work_a_stop_ended_while_paused_is_never_continued(work_open: AsyncMock) -> None:
    """The check runs after the claim, so the lock it took is freed and nothing runs."""
    work_open.return_value = False
    prepared = SimpleNamespace(
        run=SimpleNamespace(stream_id="queued_s2"), task="t", configurable={}
    )
    with (
        patch.object(executor_tasks, "prepare_run_from_item", AsyncMock(return_value=prepared)),
        patch.object(executor_tasks, "run_executor_background", AsyncMock()) as run,
        patch.object(executor_tasks, "release_lock_if_owned", AsyncMock()) as released,
        patch.object(executor_tasks, "teardown_session") as torn_down,
    ):
        result = await continue_executor_run({}, "conv-1", ITEM)

    assert result == "continuation_stopped:task-1"
    work_open.assert_awaited_once_with("conv-1", "user-1", "task-1")
    released.assert_awaited_once_with("conv-1", "queued_s2", "task-1")
    torn_down.assert_called_once_with("queued_s2")
    run.assert_not_awaited()


async def test_a_conversation_it_can_claim_resumes_the_run_here() -> None:
    prepared = SimpleNamespace(run="the run", task="triage the inbox", configurable={"c": 1})
    run = AsyncMock(return_value=RunCut.PAUSED)
    with (
        patch.object(
            executor_tasks, "prepare_run_from_item", AsyncMock(return_value=prepared)
        ) as prepare,
        patch.object(executor_tasks, "run_executor_background", run),
    ):
        result = await continue_executor_run({}, "conv-1", ITEM)

    prepare.assert_awaited_once_with("conv-1", ITEM)
    run.assert_awaited_once_with("the run", "triage the inbox", {"c": 1})
    assert result == "continued:task-1 (paused)"


async def test_a_run_with_no_logged_work_still_continues() -> None:
    item: ExecutorRunItem = {"task": "t", "configurable": {"user_id": "user-1"}, "resumes": True}
    prepared = SimpleNamespace(run="the run", task="t", configurable={})
    with (
        patch.object(executor_tasks, "prepare_run_from_item", AsyncMock(return_value=prepared)),
        patch.object(executor_tasks, "run_executor_background", AsyncMock(return_value=None)),
    ):
        assert await continue_executor_run({}, "conv-1", item) == "continued: (ended)"


async def test_a_run_that_ends_says_so() -> None:
    prepared = SimpleNamespace(run="the run", task="t", configurable={})
    with (
        patch.object(executor_tasks, "prepare_run_from_item", AsyncMock(return_value=prepared)),
        patch.object(executor_tasks, "run_executor_background", AsyncMock(return_value=None)),
    ):
        assert await continue_executor_run({}, "conv-1", ITEM) == "continued:task-1 (ended)"


@pytest.mark.parametrize(
    "attempt", [None, len(EXECUTOR_CONTINUE_BACKOFF) - 2], ids=["first", "next-to-last"]
)
async def test_a_busy_conversation_retries_the_continuation_later(attempt: int | None) -> None:
    with (
        patch.object(executor_tasks, "prepare_run_from_item", AsyncMock(return_value=None)),
        patch.object(executor_tasks, "queue_continuation", AsyncMock()) as queued,
        patch.object(executor_tasks, "end_paused_work", AsyncMock()) as finished,
    ):
        if attempt is None:
            result = await continue_executor_run({}, "conv-1", ITEM)
        else:
            result = await continue_executor_run({}, "conv-1", ITEM, attempt)

    queued.assert_awaited_once_with("conv-1", ITEM, (attempt or 0) + 1)
    finished.assert_not_awaited()
    assert result == "continuation_deferred:task-1"


async def test_a_conversation_busy_past_the_last_retry_ends_the_work_failed() -> None:
    last = len(EXECUTOR_CONTINUE_BACKOFF) - 1
    with (
        patch.object(executor_tasks, "prepare_run_from_item", AsyncMock(return_value=None)),
        patch.object(executor_tasks, "queue_continuation", AsyncMock()) as queued,
        patch.object(executor_tasks, "end_paused_work", AsyncMock()) as finished,
    ):
        result = await continue_executor_run({}, "conv-1", ITEM, last)

    queued.assert_not_awaited()
    finished.assert_awaited_once_with("conv-1", "user-1", "task-1", "queued_s1")
    assert result == "continuation_dropped:task-1"
