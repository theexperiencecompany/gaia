"""The worker job that picks a chat, todo or workflow back up once the user did what GAIA asked."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from arq import Retry
import pytest
import time_machine

from app.constants.log_tags import LogTag
from app.constants.timeline import Why
from app.constants.todos import EXECUTE_TRACKED_TODO_TASK
from app.constants.waits import (
    RESUME_WAITER_MAX_TRIES,
    WAIT_MET_CONTEXT_KEY,
    WAIT_MET_TRIGGER,
    WaitCondition,
    WaiterKind,
)
from app.models.conversation_log_models import WaitMet
from app.models.timeline_models import done, nothing
from app.models.trigger_subscription_models import TriggerOrigin
from app.models.wait_models import WaitDocument
from app.workers.task_envelope import ArqJobContext
from app.workers.tasks.wait_tasks import WorkflowNotQueuedError, resume_waiter
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import WaitResumed
from tests.helpers import last_await

MODULE = "app.workers.tasks.wait_tasks"
USER = "6812f0b3c9a14e2b7d5a91cc"
NOW = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
JOB = "job-1"
CTX: ArqJobContext = {"job_id": JOB}


def _wait(
    waiter: WaiterKind = WaiterKind.CHAT,
    waiter_id: str = "conv-1",
    *,
    condition: WaitCondition = WaitCondition.INTEGRATION_CONNECTED,
    subject_name: str = "Gmail",
    stream_id: str | None = "stream-1",
) -> WaitDocument:
    return WaitDocument(
        id="60c5590f72eef292f9545afc",
        user_id=USER,
        condition=condition,
        subject_id="gmail" if condition is WaitCondition.INTEGRATION_CONNECTED else "wf-9",
        subject_name=subject_name,
        waiter=waiter,
        waiter_id=waiter_id,
        stream_id=stream_id,
        # Half a minute past, so waited_minutes must be floored to stay an int.
        created_at=NOW - timedelta(hours=72, minutes=5, seconds=30),
    )


@dataclass
class Seams:
    user: MagicMock
    pool: MagicMock
    claim: AsyncMock
    settle: AsyncMock
    release: AsyncMock
    require_owner: AsyncMock
    unblock: AsyncMock
    accept: AsyncMock
    ports: MagicMock
    enqueue: AsyncMock
    queue_workflow: AsyncMock
    capture: MagicMock
    open_question: AsyncMock
    answer: AsyncMock


@pytest.fixture
def seams() -> Iterator[Seams]:
    user = MagicMock(user_id=USER)
    pool = MagicMock()
    with (
        time_machine.travel(NOW, tick=False),
        patch(f"{MODULE}.wait_repository.claim", AsyncMock(return_value=_wait())) as claim,
        patch(f"{MODULE}.wait_repository.settle", AsyncMock()) as settle,
        patch(f"{MODULE}.wait_repository.release", AsyncMock()) as release,
        patch(f"{MODULE}.require_owner", AsyncMock(return_value=user)) as require_owner,
        patch(f"{MODULE}.unblock_integration", AsyncMock()) as unblock,
        patch(f"{MODULE}.accept", AsyncMock()) as accept,
        patch(f"{MODULE}.runtime_ports") as runtime_ports,
        patch(f"{MODULE}.RedisPoolManager.get_pool", AsyncMock(return_value=pool)),
        patch(f"{MODULE}.enqueue_worker_job", AsyncMock()) as enqueue,
        patch(
            f"{MODULE}.WorkflowQueueService.queue_workflow_execution",
            AsyncMock(return_value=True),
        ) as queue_workflow,
        patch(f"{MODULE}.capture") as capture,
        patch(f"{MODULE}.open_question_of", AsyncMock(return_value=None)) as open_question,
        patch(f"{MODULE}.resume_with_answer", AsyncMock(return_value=True)) as answer,
    ):
        yield Seams(
            user=user,
            pool=pool,
            claim=claim,
            settle=settle,
            release=release,
            require_owner=require_owner,
            unblock=unblock,
            accept=accept,
            ports=runtime_ports.return_value,
            enqueue=enqueue,
            queue_workflow=queue_workflow,
            capture=capture,
            open_question=open_question,
            answer=answer,
        )


class TestResumeWaiter:
    async def test_a_todo_that_asked_continues_its_run_with_the_event_as_the_answer(
        self, seams: Seams
    ) -> None:
        asked = _wait(WaiterKind.TODO, "todo-1")
        seams.claim.return_value = _wait(WaiterKind.TODO, "todo-1")
        seams.open_question.return_value = asked

        await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        seams.open_question.assert_awaited_once_with(USER, WaiterKind.TODO, "todo-1")
        # Only what the user did: the fresh wake's read-only rule would contradict "carry on".
        seams.answer.assert_awaited_once_with(asked, "The user just connected Gmail.", "event")
        seams.enqueue.assert_not_awaited()
        seams.settle.assert_awaited_once()

    async def test_a_question_another_answer_closed_first_falls_back_to_a_plain_wake(
        self, seams: Seams
    ) -> None:
        seams.claim.return_value = _wait(WaiterKind.TODO, "todo-1")
        seams.open_question.return_value = _wait(WaiterKind.TODO, "todo-1")
        seams.answer.return_value = False

        await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        seams.enqueue.assert_awaited_once()

    async def test_a_chat_logs_what_was_done_on_its_conversation_so_it_answers(
        self, seams: Seams
    ) -> None:
        wait = _wait()
        await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        seams.accept.assert_awaited_once_with(
            seams.ports,
            "conv-1",
            USER,
            WaitMet(
                id=f"wait_met:{wait.id}:{wait.created_at.isoformat()}",
                condition=WaitCondition.INTEGRATION_CONNECTED,
                subject_name="Gmail",
                asked_at=wait.created_at,
            ),
        )
        seams.capture.assert_called_once_with(
            UserId(USER),
            WaitResumed(
                condition="integration_connected", waiter="chat", waited_minutes=72 * 60 + 5
            ),
        )

    async def test_a_todo_gets_a_run_woken_by_the_wait_not_a_scheduled_one(
        self, seams: Seams
    ) -> None:
        seams.claim.return_value = _wait(WaiterKind.TODO, "todo-1")
        await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        pool, task, todo_id, origin = last_await(seams.enqueue).args
        assert (pool, task, todo_id) == (seams.pool, EXECUTE_TRACKED_TODO_TASK, "todo-1")
        assert isinstance(origin, TriggerOrigin)
        assert origin.trigger_name == WAIT_MET_TRIGGER
        message = str(origin.payload["message"])
        assert message.startswith("The user just connected Gmail.")
        assert "72h5m ago" in message
        assert "only read and search" in message
        seams.accept.assert_not_awaited()

    async def test_a_workflow_gets_a_run_carrying_the_news(self, seams: Seams) -> None:
        seams.claim.return_value = _wait(WaiterKind.WORKFLOW, "wf-1")
        await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        workflow_id, user_id = last_await(seams.queue_workflow).args
        assert (workflow_id, user_id) == ("wf-1", USER)
        context = last_await(seams.queue_workflow).kwargs["context"]
        assert context[WAIT_MET_CONTEXT_KEY].startswith("The user just connected Gmail.")

    async def test_a_failed_resume_keeps_the_wait_leased_and_retries_with_backoff(
        self, seams: Seams
    ) -> None:
        wait = _wait(WaiterKind.WORKFLOW, "wf-1")
        seams.claim.return_value = wait
        seams.queue_workflow.return_value = False

        with pytest.raises(Retry) as retry:
            await resume_waiter({"job_id": JOB, "job_try": 3}, USER, "60c5590f72eef292f9545afc")

        assert isinstance(retry.value.__cause__, WorkflowNotQueuedError)
        assert "wf-1" in str(retry.value.__cause__)
        assert retry.value.defer_score == 120_000
        seams.settle.assert_not_awaited()
        seams.release.assert_not_awaited()
        seams.capture.assert_not_called()

    async def test_a_resume_that_went_through_drops_the_wait_it_holds(self, seams: Seams) -> None:
        await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        seams.settle.assert_awaited_once_with("60c5590f72eef292f9545afc", job_id=JOB)
        seams.release.assert_not_awaited()

    async def test_the_last_failed_try_releases_the_wait_and_fails_loud(self, seams: Seams) -> None:
        seams.claim.return_value = _wait(WaiterKind.WORKFLOW, "wf-1")
        seams.queue_workflow.return_value = False

        with pytest.raises(WorkflowNotQueuedError):
            await resume_waiter(
                {"job_id": JOB, "job_try": RESUME_WAITER_MAX_TRIES},
                USER,
                "60c5590f72eef292f9545afc",
            )

        seams.release.assert_awaited_once_with("60c5590f72eef292f9545afc", job_id=JOB)
        seams.settle.assert_not_awaited()

    async def test_the_try_before_the_last_still_retries(self, seams: Seams) -> None:
        seams.claim.return_value = _wait(WaiterKind.WORKFLOW, "wf-1")
        seams.queue_workflow.return_value = False

        with pytest.raises(Retry):
            await resume_waiter(
                {"job_id": JOB, "job_try": RESUME_WAITER_MAX_TRIES - 1},
                USER,
                "60c5590f72eef292f9545afc",
            )

        seams.release.assert_not_awaited()

    async def test_a_connect_lifts_the_asking_runs_block_on_the_integration(
        self, seams: Seams
    ) -> None:
        await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        seams.unblock.assert_awaited_once_with("stream-1", "gmail")

    async def test_a_configured_trigger_blocks_nothing_and_names_the_workflow(
        self, seams: Seams
    ) -> None:
        seams.claim.return_value = _wait(
            WaiterKind.WORKFLOW,
            "wf-1",
            condition=WaitCondition.WORKFLOW_TRIGGER_CONFIGURED,
            subject_name="PR digest",
        )
        await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        seams.unblock.assert_not_awaited()
        entry = last_await(seams.queue_workflow).kwargs["context"][WAIT_MET_CONTEXT_KEY]
        assert entry.startswith(
            'The user just finished setting up the trigger of the workflow "PR digest".'
        )

    async def test_the_job_claims_the_wait_it_was_queued_for_as_its_owner(
        self, seams: Seams
    ) -> None:
        await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        seams.claim.assert_awaited_once_with("60c5590f72eef292f9545afc", user_id=USER, job_id=JOB)
        seams.require_owner.assert_awaited_once_with(USER)

    async def test_a_wait_already_picked_up_or_expired_resumes_nothing(self, seams: Seams) -> None:
        seams.claim.return_value = None

        assert await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc") == nothing(
            Why.ALREADY_HANDLED
        )

        seams.accept.assert_not_awaited()
        seams.capture.assert_not_called()

    async def test_the_job_tells_what_it_picked_up_and_after_how_long(self, seams: Seams) -> None:
        wait = _wait(WaiterKind.WORKFLOW, "wf-1")
        seams.claim.return_value = wait
        told = await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")
        minutes = seams.capture.call_args.args[1].waited_minutes
        assert told == done(
            condition=wait.condition.value, waiter="workflow", waited_minutes=minutes
        )

    async def test_a_first_failed_try_waits_the_base_delay_and_says_why(self, seams: Seams) -> None:
        seams.claim.return_value = _wait(WaiterKind.WORKFLOW, "wf-1")
        seams.queue_workflow.return_value = False

        with patch(f"{MODULE}.log") as log, pytest.raises(Retry) as retry:
            await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        assert retry.value.defer_score == 30_000
        log.warning.assert_called_once_with(
            f"{LogTag.AGENT} Resuming a waiter failed; the job keeps its wait and retries",
            waiter="workflow",
            waiter_id="wf-1",
            error_type="WorkflowNotQueuedError",
            error="wf-1",
            defer_seconds=30.0,
        )

    async def test_a_cancelled_resume_keeps_the_wait_for_arq_to_rerun_the_job(
        self, seams: Seams
    ) -> None:
        seams.accept.side_effect = asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            await resume_waiter(CTX, USER, "60c5590f72eef292f9545afc")

        seams.settle.assert_not_awaited()
        seams.release.assert_not_awaited()
