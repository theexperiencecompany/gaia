"""Resume driver (app/services/hil/resume.py): background owners wake on verdicts.

Live runs get the ticket through the executor inbox; background runs have no live
run, so approvals re-enqueue the owner carrying the ticket and denials leave a
trace where the owner looks. A resume that cannot be queued raises,
so the decision's hand-off is retried.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.hil import APPROVAL_TICKET_CONTEXT_KEY
from app.constants.todos import TodoActivityEvent
from app.models.conversation_log_models import ApprovalDecided
from app.models.typed_answer import TypedAnswer
from app.services.hil.errors import ResumeNotQueuedError, UnknownResumeOwnerError
from app.services.hil.prompts import RESUMED_WORKFLOW_LEAD
from app.services.hil.resume import (
    _resume_todo,
    _resume_workflow,
    record_owner_deny,
    resume_owner_after_approval,
)
from app.services.hil.ticket import approval_ticket
from shared.py.analytics import UserId
from shared.py.analytics.catalog.hil import HilResumed
from shared.py.approvals import ApprovalDecider, ApprovalOutcome
from tests.helpers import last_await

MODULE = "app.services.hil.resume"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"


def _row(**overrides: Any) -> MagicMock:
    row = MagicMock()
    row.approval_id = "ap_bg1"
    row.conversation_id = "conv-bg"
    row.user_id = USER_ID
    row.tool_name = "GMAIL_SEND_EMAIL"
    row.summary = "Send briefing"
    row.outcome = ApprovalOutcome.APPROVED
    row.action = None
    row.feedback = None
    row.owner_run_type = None
    row.owner_id = None
    row.answered = None
    row.created_at = datetime.now(UTC)
    for key, value in overrides.items():
        setattr(row, key, value)
    return row


def _yes(feedback: str | None = None) -> ApprovalDecided:
    return ApprovalDecided(
        id="approval:ap_bg1:decided",
        approval_id="ap_bg1",
        outcome=ApprovalOutcome.APPROVED,
        decider=ApprovalDecider.USER,
        feedback=feedback,
    )


_YES = _yes()


class TestResumeAfterApproval:
    async def test_todo_resume_logs_and_reenqueues(self) -> None:
        with patch(f"{MODULE}._resume_todo", new=AsyncMock()) as resume:
            await resume_owner_after_approval(_row(owner_run_type="todo", owner_id="todo-1"), _YES)
        resume.assert_awaited_once()

    async def test_an_unknown_owner_type_raises(self) -> None:
        with pytest.raises(
            UnknownResumeOwnerError, match=r"^approval ap_bg1 names unknown owner 'cron'$"
        ):
            await resume_owner_after_approval(_row(owner_run_type="cron", owner_id="x"), _YES)

    async def test_an_approved_row_with_no_owner_id_raises(self) -> None:
        with pytest.raises(
            UnknownResumeOwnerError, match=r"^approval ap_bg1 names unknown owner 'todo'$"
        ):
            await resume_owner_after_approval(_row(owner_run_type="todo"), _YES)

    async def test_a_resume_failure_raises_to_the_tap(self) -> None:
        with patch(
            f"{MODULE}._resume_workflow",
            new=AsyncMock(side_effect=RuntimeError("redis down")),
        ):
            with pytest.raises(RuntimeError, match="redis down"):
                await resume_owner_after_approval(
                    _row(owner_run_type="workflow", owner_id="wf-1"), _YES
                )


class TestResumeTodo:
    async def test_resume_enqueues_into_the_parked_conversation(self) -> None:
        pool = MagicMock()
        enqueued: dict[str, Any] = {}

        async def _fake_enqueue(pool_arg: Any, fn: str, *args: Any, **kwargs: Any) -> None:
            enqueued.update(fn=fn, args=args)

        with (
            patch(
                "app.utils.redis_utils.RedisPoolManager.get_pool",
                new=AsyncMock(return_value=pool),
            ),
            patch(
                f"{MODULE}.enqueue_worker_job",
                new=_fake_enqueue,
            ),
            patch(f"{MODULE}.record_todo_activity", new=AsyncMock()),
        ):
            await _resume_todo(_row(owner_run_type="todo", owner_id="todo-9"), "todo-9")
        # The parked conversation — never a fresh session. A fresh uuid would
        # orphan the parked run's thread, checkpoint, and partial results.
        assert enqueued["fn"] == "resume_tracked_todo"
        assert enqueued["args"] == ("todo-9", "conv-bg", "ap_bg1", "Send briefing")


class TestResumeWorkflow:
    async def test_what_they_had_answered_goes_on_with_the_run_and_is_kept_no_longer(self) -> None:
        queue = AsyncMock(return_value=True)
        answered = TypedAnswer(question="Which database?", words="Use Tasks")
        row = _row(owner_run_type="workflow", owner_id="wf-7", answered=answered)
        with (
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.queue_workflow_execution",
                new=queue,
            ),
            patch(f"{MODULE}.approval_ledger_repository.forget_answer", AsyncMock()) as forget,
        ):
            await _resume_workflow(row, "wf-7", _YES)

        assert last_await(queue).kwargs == {"answered": answered}
        forget.assert_awaited_once_with("ap_bg1")

    async def test_requeued_with_the_ticket_to_redeem(self) -> None:
        queued: dict[str, Any] = {}

        async def _fake_queue(
            workflow_id: str, user_id: str, context: Any, *, answered: TypedAnswer | None
        ) -> bool:
            queued.update(workflow_id=workflow_id, user_id=user_id, context=context)
            return True

        with patch(
            "app.services.workflow.queue_service.WorkflowQueueService.queue_workflow_execution",
            new=_fake_queue,
        ):
            await _resume_workflow(_row(owner_run_type="workflow", owner_id="wf-7"), "wf-7", _YES)
        assert queued["workflow_id"] == "wf-7"
        assert queued["context"] == {
            APPROVAL_TICKET_CONTEXT_KEY: (
                "This run continues the workflow's previous run, which stopped to ask the user. "
                "They approved what it asked, which is the approval the workflow waited for: the "
                "steps before it are done, so never redo them or ask again. Run the approved "
                "step, then do only what comes after it.\n"
                "APPROVAL_READY ap_bg1: the user approved Send briefing (0h0m old). "
                'Run it now with execute(tool_name="approve", data={"id": "ap_bg1"}) and continue '
                "with its result. If it is no longer needed, say so instead of running it."
            )
        }

    def test_a_yes_with_a_change_hands_the_redo_its_amendment_id(self) -> None:
        ticket = approval_ticket(_row(), _yes("send it to Sam too"))

        assert "Do not run the stored call" in ticket
        assert 'execute(tool_name="GMAIL_SEND_EMAIL", ' in ticket
        assert 'amends="ap_bg1")' in ticket

    async def test_a_workflow_the_queue_refused_raises(self) -> None:
        with (
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.queue_workflow_execution",
                new=AsyncMock(return_value=False),
            ),
            pytest.raises(
                ResumeNotQueuedError,
                match=r"^the workflow resume for approval ap_bg1 was not queued$",
            ),
        ):
            await _resume_workflow(_row(owner_run_type="workflow", owner_id="wf-7"), "wf-7", _YES)


class TestResumedEvent:
    async def test_todo_resume_emits_event_with_user_id(self) -> None:
        pool = MagicMock()
        with (
            patch(
                "app.utils.redis_utils.RedisPoolManager.get_pool",
                new=AsyncMock(return_value=pool),
            ),
            patch(
                f"{MODULE}.enqueue_worker_job",
                new=AsyncMock(),
            ),
            patch(f"{MODULE}.record_todo_activity", new=AsyncMock()),
            patch("app.services.hil.resume.capture") as capture,
        ):
            await _resume_todo(_row(owner_run_type="todo", owner_id="todo-9"), "todo-9")

        capture.assert_called_once_with(
            UserId(USER_ID), HilResumed(approval_id="ap_bg1", owner_run_type="todo")
        )

    async def test_workflow_resume_emits_event_with_user_id(self) -> None:
        async def _fake_queue(
            workflow_id: str, user_id: str, context: Any, *, answered: TypedAnswer | None
        ) -> bool:
            return True

        with (
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.queue_workflow_execution",
                new=_fake_queue,
            ),
            patch("app.services.hil.resume.capture") as capture,
        ):
            await _resume_workflow(_row(owner_run_type="workflow", owner_id="wf-7"), "wf-7", _YES)

        capture.assert_called_once_with(
            UserId(USER_ID), HilResumed(approval_id="ap_bg1", owner_run_type="workflow")
        )


@dataclass
class ResumeSeams:
    """The resume driver's seams, each answering only for the parked row's own ids."""

    pool: MagicMock
    enqueue: AsyncMock
    queue_workflow: AsyncMock
    append_activity: AsyncMock


@pytest.fixture
def seams() -> Iterator[ResumeSeams]:
    pool = MagicMock()

    with (
        patch(f"{MODULE}.RedisPoolManager.get_pool", new=AsyncMock(return_value=pool)),
        patch(f"{MODULE}.enqueue_worker_job", new=AsyncMock()) as enqueue,
        patch(
            f"{MODULE}.WorkflowQueueService.queue_workflow_execution", new=AsyncMock()
        ) as queue_workflow,
        patch(f"{MODULE}.record_todo_activity", new=AsyncMock(return_value=True)) as activity,
        patch(f"{MODULE}.capture"),
    ):
        yield ResumeSeams(
            pool=pool,
            enqueue=enqueue,
            queue_workflow=queue_workflow,
            append_activity=activity,
        )


class TestResumeRouting:
    async def test_a_todo_owner_is_reenqueued_into_its_parked_conversation(
        self, seams: ResumeSeams
    ) -> None:
        await resume_owner_after_approval(_row(owner_run_type="todo", owner_id="todo-9"), _YES)

        seams.enqueue.assert_awaited_once_with(
            seams.pool, "resume_tracked_todo", "todo-9", "conv-bg", "ap_bg1", "Send briefing"
        )
        seams.queue_workflow.assert_not_awaited()

    async def test_a_todo_grant_is_logged_on_that_todo_at_the_decision(
        self, seams: ResumeSeams
    ) -> None:
        """Logged here, at the hand-off, not by the resume job, which a busy chat defers and reruns."""
        await resume_owner_after_approval(_row(owner_run_type="todo", owner_id="todo-9"), _YES)

        seams.append_activity.assert_awaited_once_with(
            "todo-9",
            USER_ID,
            TodoActivityEvent.APPROVAL_GRANTED,
            {"approval": "ap_bg1", "action": "Send briefing"},
        )

    async def test_a_workflow_grant_logs_nothing_on_a_todo(self, seams: ResumeSeams) -> None:
        await resume_owner_after_approval(_row(owner_run_type="workflow", owner_id="wf-7"), _YES)

        seams.append_activity.assert_not_awaited()

    async def test_a_workflow_owner_is_requeued_with_its_ticket(self, seams: ResumeSeams) -> None:
        await resume_owner_after_approval(_row(owner_run_type="workflow", owner_id="wf-7"), _YES)

        seams.queue_workflow.assert_awaited_once_with(
            "wf-7",
            USER_ID,
            {
                APPROVAL_TICKET_CONTEXT_KEY: (
                    f"{RESUMED_WORKFLOW_LEAD}\n{approval_ticket(_row(owner_run_type='workflow'), _YES)}"
                )
            },
            answered=None,
        )
        seams.enqueue.assert_not_awaited()

    async def test_a_failed_enqueue_raises(self, seams: ResumeSeams) -> None:
        seams.enqueue.side_effect = RuntimeError("redis down")

        with pytest.raises(RuntimeError, match="redis down"):
            await resume_owner_after_approval(_row(owner_run_type="todo", owner_id="todo-9"), _YES)


class TestDenyTrace:
    @pytest.mark.parametrize(
        ("feedback", "detail"),
        [
            (
                "too pricey",
                {"approval": "ap_bg1", "action": "Send briefing", "feedback": "too pricey"},
            ),
            (None, {"approval": "ap_bg1", "action": "Send briefing"}),
        ],
        ids=["with-words", "bare"],
    )
    async def test_a_todo_deny_is_logged_on_that_todo(
        self, seams: ResumeSeams, feedback: str | None, detail: str
    ) -> None:
        await record_owner_deny(_row(owner_run_type="todo", owner_id="todo-3"), feedback)

        seams.append_activity.assert_awaited_once_with(
            "todo-3", USER_ID, TodoActivityEvent.APPROVAL_DENIED, detail
        )

    async def test_workflow_and_live_denies_record_nothing(self, seams: ResumeSeams) -> None:
        await record_owner_deny(_row(owner_run_type="workflow", owner_id="wf-1"), None)
        await record_owner_deny(_row(), None)

        seams.append_activity.assert_not_awaited()
