"""The user's yes or no to the calls a task stopped at, held for a moment so it can be taken back.

A yes may come with the user's own words for the one text a call puts in front of somebody. They
go into the stored call before it is allowed, so what runs is what they wrote.
"""

from app.agents.tools.execute.dispatch import ToolSpace, dispatch_config_for, dispatch_tool
from app.constants.hil import GMAIL_SEND_DRAFT_TOOL, OWN_WORDS_CHANGE
from app.constants.mail_threads import GMAIL_UPDATE_DRAFT_TOOL
from app.constants.tasks import SEND_HOLD
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.outbox import outbox_repository
from app.db.unit_of_work import unit_of_work
from app.models.execute_models import AllowedEffect, Exposure
from app.models.hil_models import ApprovalLedgerDocument
from app.models.integrations.gmail import GmailSendDraftArguments
from app.models.outbox_models import ApprovalAnswer, Owed
from app.models.task_ask_models import LinkAnswer
from app.schemas.hil_schemas import BatchDecisionItem, DecisionRefusal
from app.schemas.tasks import TaskDecideRequest
from app.services.hil.describe import words_key
from app.services.hil.draft_send import draft_digest
from app.services.hil.ledger_decide import decide_ledger, decide_ledger_batch
from app.services.mail.draft_reader import read_gmail_draft
from app.services.tasks.answered import drop_last_answer, keep_last_answer
from app.services.tasks.errors import nothing_asked
from app.services.tasks.keeping_up import state_changed
from shared.py.analytics.context import analytics_context, current_analytics_context


class AnswerNotGivenError(Exception):
    """Some of the user's answers did not get through; the next try gives those that are left."""


@unit_of_work
async def answer_soon(user_id: str, task_id: str, request: TaskDecideRequest) -> None:
    """Have the user's answer to a task's approvals count in a moment; raise when none of them waits."""
    waiting = (await approval_ledger_repository.pending_by_task(user_id)).get(task_id, [])
    asked = [row.approval_id for row in waiting if row.approval_id in request.approval_ids]
    answer_at = await approval_ledger_repository.hold_answer(asked) if asked else None
    if answer_at is None:
        raise nothing_asked()
    await outbox_repository.add(
        [
            Owed(
                payload=ApprovalAnswer(
                    user_id=user_id,
                    task_id=task_id,
                    approval_ids=asked,
                    decision=request.decision,
                    words=request.words,
                    words_for=request.words_for,
                    answer_at=answer_at,
                    given_in=current_analytics_context(),
                ),
                key=f"{asked[0]}:{answer_at.isoformat()}",
                wait=SEND_HOLD,
            )
        ],
        user_id=user_id,
    )
    answer = LinkAnswer.YES if request.decision == "approve" else LinkAnswer.NO
    changed = [request.words, *request.words_for.values()]
    await keep_last_answer(
        user_id, task_id, answer, asked, "\n\n".join(filter(None, changed)) or None
    )
    state_changed(user_id)


@unit_of_work
async def take_back(user_id: str, task_id: str) -> None:
    """Undo an answer that is still held; refused once it counts."""
    if not await approval_ledger_repository.take_back_answer(user_id, task_id):
        raise nothing_asked()
    await drop_last_answer(user_id, task_id)
    state_changed(user_id)


async def give_held_answer(owed: ApprovalAnswer) -> None:
    """Give an answer whose hold is over, if it still stands."""
    rows = await approval_ledger_repository.held_until(owed.approval_ids, owed.answer_at)
    if not rows:
        return
    with analytics_context(owed.given_in):
        if len(rows) == 1:
            change = await _put_in_their_words(rows[0], owed.words) if owed.words else None
            await decide_ledger(
                rows[0].approval_id,
                user_id=owed.user_id,
                kind=owed.decision,
                feedback=change,
                via="card",
            )
            return
        outcomes = await decide_ledger_batch(
            owed.user_id,
            [
                BatchDecisionItem(
                    approval_id=row.approval_id,
                    decision=owed.decision,
                    feedback=(
                        await _put_in_their_words(row, own)
                        if (own := owed.words_for.get(row.approval_id)) is not None
                        else None
                    ),
                )
                for row in rows
            ],
        )
    failed = [each.approval_id for each in outcomes if each.reason is DecisionRefusal.ERROR]
    if failed:
        raise AnswerNotGivenError(", ".join(failed))


async def _put_in_their_words(row: ApprovalLedgerDocument, words: str) -> str | None:
    """Put the user's words into the stored call; return the change GAIA has to make itself when that cannot be done."""
    key = words_key(row.tool_name, row.args)
    if key is not None:
        await approval_ledger_repository.reword(
            row.approval_id, args={**row.args, key: words}, draft_digest=row.approved_draft_digest
        )
        return None
    if row.tool_name == GMAIL_SEND_DRAFT_TOOL and await _reword_draft(row, words):
        return None
    return OWN_WORDS_CHANGE.format(words=words)


async def _reword_draft(row: ApprovalLedgerDocument, words: str) -> bool:
    """Put the user's words into the saved draft a call sends; False when Gmail or its attachments are in the way."""
    draft_id = GmailSendDraftArguments.model_validate(row.args).draft_id
    draft = await read_gmail_draft(row.user_id, draft_id, account=row.account)
    if draft.attachments or not draft.to:
        # Gmail replaces a draft whole, and its files are not ours to put back.
        return False
    written = await dispatch_tool(
        user_id=row.user_id,
        tool_name=GMAIL_UPDATE_DRAFT_TOOL,
        data={
            "draft_id": draft_id,
            "body": words,
            "is_html": False,
            "subject": draft.subject,
            "recipient_email": draft.to[0],
            "extra_recipients": draft.to[1:],
            "cc": draft.cc,
            "bcc": draft.bcc,
            **({"thread_id": draft.thread_id} if draft.thread_id else {}),
        },
        config=await dispatch_config_for(row.user_id),
        account=row.account,
        space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
    )
    if not written.ok:
        return False
    now = await read_gmail_draft(row.user_id, draft_id, account=row.account)
    await approval_ledger_repository.reword(
        row.approval_id, args=row.args, draft_digest=draft_digest(now)
    )
    return True
