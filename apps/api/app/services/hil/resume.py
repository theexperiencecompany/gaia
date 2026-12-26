"""Wake a task parked on an approval once it is decided.

A live run gets the ticket through the executor inbox. A task's run has ended by then, so the
decision is kept as an event of the task: its next run goes on where the parked one stopped,
after the call a yes allowed is made, or with what the user said after a no. An answer that cannot be
kept raises, and the decision's hand-off is retried by the sweeper.
"""

from datetime import UTC, datetime

from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import ApprovalDecided
from app.models.hil_models import ApprovalLedgerDocument
from app.models.task_models import TaskAnswer
from app.models.typed_answer import TypedAnswer
from app.services.analytics_service import capture
from app.services.conversation.screen import decided_status
from app.services.hil.errors import UnknownResumeOwnerError
from app.services.hil.prompts import (
    TASK_DENIED_NOTE,
    TASK_EXPIRED_NOTE,
    TASK_INSTEAD_NOTE,
    TASK_NOT_APPROVED_ASK,
)
from app.services.hil.ticket import approval_ticket
from app.services.tasks.state import starts_again
from shared.py.analytics import UserId
from shared.py.analytics.catalog.hil import HilResumed
from shared.py.approvals import ApprovalOutcome, ApprovalStatus


def _task_of(row: ApprovalLedgerDocument) -> str:
    if row.owner_run_type != "task" or not row.owner_id:
        raise UnknownResumeOwnerError(row.approval_id, row.owner_run_type)
    return row.owner_id


async def resume_task_after_approval(
    row: ApprovalLedgerDocument, decision: ApprovalDecided
) -> None:
    """Keep the yes for the run that makes the call and goes on where the parked one stopped."""
    if await _hand_on(row, _task_of(row), decision):
        capture(UserId(row.user_id), HilResumed(approval_id=row.approval_id, owner_run_type="task"))


@unit_of_work
async def _hand_on(row: ApprovalLedgerDocument, task_id: str, decision: ApprovalDecided) -> bool:
    """Move the yes and what the user had typed to the task, both or neither; False when it has them.

    A yes with a change cannot run as stored, so the agent gets a ticket to make the changed call.
    """
    is_changed = decided_status(decision) is ApprovalStatus.APPROVED_WITH_CHANGE
    is_new = await task_event_repository.answer(
        row.user_id,
        task_id,
        f"approval:{row.approval_id}",
        TaskAnswer(
            note=approval_ticket(row, decision) if is_changed else row.summary,
            conversation_id=row.conversation_id,
            approved=row.summary,
            approval_id=None if is_changed else row.approval_id,
            answered=row.answered,
        ),
        datetime.now(UTC),
    )
    await approval_ledger_repository.forget_answer(row.approval_id)
    return is_new


@unit_of_work
async def tell_task_no(row: ApprovalLedgerDocument, outcome: ApprovalOutcome) -> None:
    """Let a task go on without what the user refused or never answered; raises when that is not kept.

    A plain no to a task that comes round again by itself needs no run: it was not done, and that is all.
    """
    task_id = _task_of(row)
    if outcome is ApprovalOutcome.DENIED and row.replaces_id is not None:
        # The mail this was to send again is left out, or goes the way their words say.
        await approval_ledger_repository.settle_undelivered([row.replaces_id])
    if outcome is ApprovalOutcome.DENIED and row.feedback is None:
        triggers = await task_trigger_repository.for_tasks(row.user_id, [task_id])
        if starts_again(triggers.get(task_id, [])):
            return
    said = f' They said: "{row.feedback}".' if row.feedback else ""
    note = TASK_EXPIRED_NOTE.format(action=row.summary, said=said)
    if outcome is ApprovalOutcome.DENIED:
        note = (
            TASK_INSTEAD_NOTE.format(action=row.summary, words=row.feedback)
            if row.feedback
            else TASK_DENIED_NOTE.format(action=row.summary)
        )
    await task_event_repository.answer(
        row.user_id,
        task_id,
        f"approval:{row.approval_id}",
        TaskAnswer(
            note=note,
            conversation_id=row.conversation_id,
            answered=(
                TypedAnswer(
                    question=TASK_NOT_APPROVED_ASK.format(action=row.summary), words=row.feedback
                )
                if row.feedback
                else None
            ),
        ),
        datetime.now(UTC),
    )
