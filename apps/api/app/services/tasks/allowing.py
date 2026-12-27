"""The user's yes or no to the calls a task stopped at, held for a moment so it can be taken back.

A yes may come with the user's own words for the one text a call puts in front of somebody, and
without some of its files. Both go into the stored call before it is allowed, so what runs is what
they said yes to.
"""

from collections.abc import Sequence

from app.constants.hil import OWN_WORDS_CHANGE, WITHOUT_FILES
from app.constants.tasks import SEND_HOLD
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.outbox import outbox_repository
from app.db.unit_of_work import unit_of_work
from app.models.hil_models import ApprovalLedgerDocument
from app.models.outbox_models import ApprovalAnswer, Owed
from app.models.task_ask_models import LinkAnswer
from app.schemas.hil_schemas import BatchDecisionItem, DecisionRefusal
from app.schemas.tasks import TaskDecideRequest
from app.services.analytics_service import capture
from app.services.hil.call_files import are_as_asked, call_of, without_files
from app.services.hil.describe import with_words
from app.services.hil.draft_send import draft_digest, read_draft
from app.services.hil.held_mail import HELD_DRAFTS, HeldDraft
from app.services.hil.ledger_decide import decide_ledger, decide_ledger_batch
from app.services.tasks.answered import drop_last_answer, keep_last_answer
from app.services.tasks.ask_files import can_leave_out, files_asked, left_out_of
from app.services.tasks.errors import nothing_asked
from app.services.tasks.keeping_up import state_changed
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskFilesLeftOut
from shared.py.analytics.context import analytics_context, current_analytics_context


class AnswerNotGivenError(Exception):
    """Some of the user's answers did not get through; the next try gives those that are left."""


@unit_of_work
async def answer_soon(user_id: str, task_id: str, request: TaskDecideRequest) -> None:
    """Have the user's answer to a task's approvals count in a moment; raise when none of them waits."""
    waiting = (await approval_ledger_repository.pending_by_task(user_id)).get(task_id, [])
    rows = [row for row in waiting if row.approval_id in request.approval_ids]
    if request.without_files and not set(request.without_files) <= await can_leave_out(rows):
        raise nothing_asked()
    asked = [row.approval_id for row in rows]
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
                    without_files=request.without_files,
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
            change = await _made_theirs(rows[0], owed)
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
                    feedback=await _made_theirs(row, owed),
                )
                for row in rows
            ],
        )
    failed = [each.approval_id for each in outcomes if each.reason is DecisionRefusal.ERROR]
    if failed:
        raise AnswerNotGivenError(", ".join(failed))


async def _made_theirs(row: ApprovalLedgerDocument, owed: ApprovalAnswer) -> str | None:
    """Put the user's words into the stored call and take out the files they left out, before it is allowed.

    Returns the change GAIA has to make itself, for words a call has no place for. Files are never
    left to GAIA: when one cannot be taken out this raises, and nothing is sent.
    """
    words = owed.words_for.get(row.approval_id, owed.words)
    gone = left_out_of(row.approval_id, owed.without_files)
    if words is None and not gone:
        return None
    draft = HELD_DRAFTS.get(row.tool_name)
    if draft is not None:
        await _change_draft(row, draft, words, gone)
        return None
    args = without_files(row.tool_name, row.args, gone)
    said = None if words is None else with_words(row.tool_name, args, words)
    if said is not None:
        args = said
    if args != row.args:
        await approval_ledger_repository.change_call(
            row.approval_id,
            args=args,
            summary=await _said_without(row, gone),
            draft_digest=row.approved_draft_digest,
        )
        _count_left_out(row, gone)
    return OWN_WORDS_CHANGE.format(words=words) if words is not None and said is None else None


async def _change_draft(
    row: ApprovalLedgerDocument, held: HeldDraft, words: str | None, gone: Sequence[str]
) -> None:
    """Make the same changes in the saved draft a call sends, and have the yes be for what it is then.

    One that is no longer what the user was shown is left alone: it is refused when it is to be sent.
    """
    call = call_of(row)
    draft = await read_draft(row.user_id, call)
    if draft_digest(draft) != row.approved_draft_digest:
        return
    # A try that broke off after this did it already.
    gone = [file.id for file in draft.files if file.id in gone]
    if words is None and not gone:
        return
    # Another file of the same name and size is only told apart by what is in it.
    if draft.files and not await are_as_asked(row.user_id, call, await files_asked(row)):
        return
    summary = await _said_without(row, gone)
    await held.rewrite(
        row.user_id, held.named_in(row.args), account=row.account, words=words, without=gone
    )
    now = await read_draft(row.user_id, call)
    kept = [file.name for file in draft.files if file.id not in gone]
    if [file.name for file in now.files] != kept:
        raise AnswerNotGivenError(f"{row.approval_id}: the draft did not let go of its files")
    await approval_ledger_repository.change_call(
        row.approval_id, args=row.args, summary=summary, draft_digest=draft_digest(now)
    )
    _count_left_out(row, gone)


def _count_left_out(row: ApprovalLedgerDocument, gone: Sequence[str]) -> None:
    if gone:
        capture(UserId(row.user_id), TaskFilesLeftOut(count=len(gone)))


async def _said_without(row: ApprovalLedgerDocument, gone: Sequence[str]) -> str:
    """Return what a call does, with the files it now goes without."""
    names = [file.name for file in await files_asked(row) if file.id in gone]
    if not names:
        return row.summary
    return WITHOUT_FILES.format(summary=row.summary, names=" and ".join(names))
