"""Which settled approvals a reply must account for when it reports finished work.

A decision that lands as a run ends, or after it, is carried out by a run that continues it,
and only that run reports. Its report can leave the decision out (a question is a run's whole
report), so the reply is told from the log, never left to guess that skipped work was done.
"""

from collections.abc import Sequence

from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import ApprovalRequested, FinishedWork, WorkStarted
from app.models.hil_models import ApprovalLedgerDocument
from shared.py.approvals import ApprovalOutcome


async def settled_asks(
    conversation_id: str, user_id: str, finished: Sequence[FinishedWork]
) -> list[ApprovalLedgerDocument]:
    """Return the settled approvals finished asked, and those skipped in the runs it continues.

    An earlier run's yes is left out: the run that continues it carried it out and says how it went.
    """
    own = {approval_id for work in finished for approval_id in work.decided_approvals}
    asked = [approval_id for work in finished for approval_id in work.decided_approvals]
    for work in finished:
        asked += await _asked_by_the_runs_it_continues(conversation_id, user_id, work)
    rows = [
        await approval_ledger_repository.get_by_approval_id(approval_id)
        for approval_id in dict.fromkeys(asked)
    ]
    return [
        row
        for row in rows
        if row is not None
        and row.outcome is not None
        and (row.approval_id in own or row.outcome is not ApprovalOutcome.APPROVED)
    ]


async def _asked_by_the_runs_it_continues(
    conversation_id: str, user_id: str, work: FinishedWork
) -> list[str]:
    asked: list[str] = []
    runs: list[str] = [work.task_id]
    for run in runs:
        entries = await conversation_log_repository.read_task_entries(
            conversation_id, user_id=user_id, through_seq=work.seq, task_ids=[run]
        )
        for logged in entries or []:
            entry = logged.entry
            if isinstance(entry, WorkStarted):
                if entry.continues is not None and entry.continues not in runs:
                    runs.append(entry.continues)
            elif isinstance(entry, ApprovalRequested) and run != work.task_id:
                asked.append(entry.approval_id)
    return asked
