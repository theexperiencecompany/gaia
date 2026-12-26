"""What the user tells GAIA to do instead of pressing yes or no.

Their words are a yes with a change ("yes, but at 8") or a no with something else in its place
("no, ask her for Friday"). Either way nothing runs as it was shown: GAIA goes on from what they
wrote, and what it then does asks again unless those words allow it.
"""

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime

from app.constants.hil import (
    HIL_INSTEAD_CRITERIA,
    HIL_INSTEAD_INSTRUCTIONS,
    HIL_INSTEAD_LINE,
    HIL_INSTEAD_QUESTION_KEY,
    HIL_JEV_TIMEOUT_SECONDS,
    ApprovalDecision,
)
from app.constants.llm_ledger import HIL_INSTEAD_LABEL
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.unit_of_work import unit_of_work
from app.models.hil_models import ApprovalLedgerDocument
from app.models.task_models import TaskAnswer, TaskDocument
from app.models.typed_answer import TypedAnswer
from app.schemas.hil_schemas import BatchDecisionItem
from app.schemas.tasks import TaskRewriteRequest
from app.services.hil.jev_client import post_decisions
from app.services.hil.ledger_decide import decide_ledger_batch
from app.services.hil.prompts import TASK_INSTEAD_NOTE, TASK_NOT_APPROVED_ASK
from app.services.tasks.errors import nothing_asked
from app.services.tasks.keeping_up import state_changed
from app.services.tasks.resending import go_on_as_they_say
from shared.py.wide_events import log


async def do_instead(user_id: str, task_id: str, chosen: Sequence[str], words: str) -> None:
    """Have GAIA do what the user wrote in place of what it asked for or did not get done; raise when nothing waits.

    chosen names some of several approvals; empty means all the task waits on.
    """
    waiting = (await approval_ledger_repository.pending_by_task(user_id)).get(task_id, [])
    if not waiting and not chosen:
        await go_on_as_they_say(user_id, task_id, words)
        return
    asked = [row for row in waiting if not chosen or row.approval_id in chosen]
    if not asked:
        raise nothing_asked()
    decision = await _read(asked, words, user_id)
    await _decide(user_id, [row.approval_id for row in asked], decision, words)


async def set_aside(user_id: str, task: TaskDocument, request: TaskRewriteRequest) -> None:
    """Drop the text they did not want and go on from what they wrote in its place; the reading was a no."""
    if request.approval_ids:
        await _decide(user_id, request.approval_ids, "deny", request.change)
        return
    await _drop_draft(user_id, task, request.change)


@unit_of_work
async def _drop_draft(user_id: str, task: TaskDocument, words: str) -> None:
    """Take a mail GAIA had ready off the task and hand the task their words, both or neither."""
    kept = await task_ask_repository.get(task.id, user_id=user_id)
    if kept is None or kept.draft is None:
        raise nothing_asked()
    await task_ask_repository.delete(task.id, user_id=user_id)
    action = f"Send {kept.draft.to_name} the mail “{kept.draft.subject}”"
    now = datetime.now(UTC)
    await task_event_repository.answer(
        user_id,
        task.id,
        f"instead:{now.isoformat()}",
        TaskAnswer(
            note=TASK_INSTEAD_NOTE.format(action=action, words=words),
            answered=TypedAnswer(question=TASK_NOT_APPROVED_ASK.format(action=action), words=words),
        ),
        now,
    )
    state_changed(user_id)


async def _decide(
    user_id: str, approval_ids: Sequence[str], decision: ApprovalDecision, words: str
) -> None:
    outcomes = await decide_ledger_batch(
        user_id,
        [
            BatchDecisionItem(approval_id=each, decision=decision, feedback=words)
            for each in approval_ids
        ],
    )
    if not all(outcome.resolved for outcome in outcomes):
        raise nothing_asked()


async def _read(
    asked: Sequence[ApprovalLedgerDocument], words: str, user_id: str
) -> ApprovalDecision:
    """Say whether they still want it done, changed; unread words are a no, which carries them all the same."""
    try:
        async with asyncio.timeout(HIL_JEV_TIMEOUT_SECONDS):
            body = await post_decisions(
                {"gaia_asked_to_do": [row.summary for row in asked], "user_wrote": words},
                {
                    HIL_INSTEAD_QUESTION_KEY: {
                        "type": "noul",
                        "instructions": HIL_INSTEAD_INSTRUCTIONS,
                        "criteria": dict(HIL_INSTEAD_CRITERIA),
                    }
                },
                label=HIL_INSTEAD_LABEL,
                user_id=user_id,
            )
        still_wanted = body.noul(HIL_INSTEAD_QUESTION_KEY)
    except Exception as e:  # a yes is never guessed: a no does nothing until GAIA read the words
        log.warning("task_instead.unread", error=str(e)[:300], error_type=type(e).__name__)
        return "deny"
    log.set(task_instead={"still_wanted": still_wanted})
    return "approve" if still_wanted >= HIL_INSTEAD_LINE else "deny"
