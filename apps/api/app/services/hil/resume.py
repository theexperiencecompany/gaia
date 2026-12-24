"""Resume driver: wake a background owner parked on a decided approval.

Live runs get the ticket through the executor inbox. Background runs have no
live run to wake, so an approval RE-ENQUEUES the owning work carrying the ticket
(that resume is the one continuation), and a denial leaves a trace where the
owner actually looks:

- Tracked todos: log the grant on the todo's activity and re-enqueue the todo
  in its parked conversation, which redeems the ticket; a denial is recorded on
  the same log, which its next run reads.
- Workflows: re-queue with the ticket in the trigger context, so the run
  redeems it and continues with the trace in its conversation.

Every resume costs a fresh human tap, so no count cap is needed; one that
cannot be enqueued raises, and the decision's hand-off is retried by the sweeper.
"""

from app.constants.hil import APPROVAL_TICKET_CONTEXT_KEY
from app.constants.todos import TodoActivityEvent
from app.constants.waits import ANSWERED_CONTEXT_KEY
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.conversation_log_models import ApprovalDecided
from app.models.hil_models import ApprovalLedgerDocument
from app.services.analytics_service import capture
from app.services.hil.errors import ResumeNotQueuedError, UnknownResumeOwnerError
from app.services.hil.prompts import RESUMED_WORKFLOW_LEAD
from app.services.hil.ticket import approval_ticket
from app.services.todo_activity import record_todo_activity
from app.services.workflow.queue_service import WorkflowQueueService
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import UserId
from shared.py.analytics.catalog.hil import HilResumed


async def resume_owner_after_approval(
    row: ApprovalLedgerDocument, decision: ApprovalDecided
) -> None:
    """Re-enqueue the background owner parked on this approved row; the decision's hand-off lease makes it once."""
    if row.owner_id is None:
        raise UnknownResumeOwnerError(row.approval_id, row.owner_run_type)
    match row.owner_run_type:
        case "todo":
            await _resume_todo(row, row.owner_id)
        case "workflow":
            await _resume_workflow(row, row.owner_id, decision)
        case _:
            raise UnknownResumeOwnerError(row.approval_id, row.owner_run_type)


async def record_owner_deny(row: ApprovalLedgerDocument, feedback: str | None) -> None:
    """Leave a denial trace where a background owner looks. Never raises."""
    if row.owner_run_type != "todo" or not row.owner_id:
        return
    await record_todo_activity(
        row.owner_id,
        row.user_id,
        TodoActivityEvent.APPROVAL_DENIED,
        {"approval": row.approval_id, "action": row.summary}
        | ({"feedback": feedback} if feedback else {}),
    )


async def _resume_todo(row: ApprovalLedgerDocument, todo_id: str) -> None:
    """Resume in the PARKED conversation so the receipt joins the run's own thread.

    The lock/defer machinery stays the arbiter of concurrency, exactly like a
    scheduled fire. The grant is logged here, at the hand-off, because
    the resume job itself may be deferred and run again.
    """
    await record_todo_activity(
        todo_id,
        row.user_id,
        TodoActivityEvent.APPROVAL_GRANTED,
        {"approval": row.approval_id, "action": row.summary},
    )
    pool = await RedisPoolManager.get_pool()
    await enqueue_worker_job(
        pool,
        "resume_tracked_todo",
        todo_id,
        row.conversation_id,
        row.approval_id,
        row.summary,
    )
    capture(UserId(row.user_id), HilResumed(approval_id=row.approval_id, owner_run_type="todo"))


async def _resume_workflow(
    row: ApprovalLedgerDocument, workflow_id: str, decision: ApprovalDecided
) -> None:
    """Re-queue the workflow with the ticket in its trigger context, so the run redeems the granted step.

    Re-enters through the normal queue; the ticket names the approval, so the deterministic job id
    dedups a racing re-fire.
    """
    queued = await WorkflowQueueService.queue_workflow_execution(
        workflow_id,
        row.user_id,
        {
            APPROVAL_TICKET_CONTEXT_KEY: f"{RESUMED_WORKFLOW_LEAD}\n{approval_ticket(row, decision)}",
            **({ANSWERED_CONTEXT_KEY: row.answered} if row.answered else {}),
        },
    )
    if not queued:
        raise ResumeNotQueuedError(row.approval_id, row.owner_run_type)
    if row.answered:
        # The queued run holds it now.
        await approval_ledger_repository.forget_answer(row.approval_id)
    capture(
        UserId(row.user_id),
        HilResumed(approval_id=row.approval_id, owner_run_type="workflow"),
    )
