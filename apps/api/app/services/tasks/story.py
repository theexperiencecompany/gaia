"""What led to an ask, as the steps its page shows: what started the task, what GAIA did, what the user answered.

Every step is read from what is stored about the task, so a task of any kind has its story, and none
of it is a model's to make up.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from itertools import groupby
from typing import Final

from app.config.oauth_config import get_integration_by_id
from app.constants.hil import GMAIL_SENDING_TOOLS
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.tasks import TaskNeed, TaskOrigin
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_runs import task_run_repository
from app.models.hil_models import ApprovalLedgerDocument
from app.models.task_ask_models import AskMail, AskStep, StepBy
from app.models.task_models import TaskAsk, TaskDocument, TaskPast, TaskRunDocument
from app.utils.general_utils import clip_text
from shared.py.approvals import ApprovalOutcome

#: Older steps than these are on the task's own page.
STEPS_BEFORE: Final = 3
#: A run's own first sentence, as the line of its step.
_LINE_MAX_CHARS: Final = 110
#: Answers given within this of each other were one press.
_ONE_PRESS: Final = timedelta(minutes=1)
_STARTED: Final = {
    TaskOrigin.CHAT: "asked GAIA",
    TaskOrigin.APP: "set this up",
    TaskOrigin.TEMPLATE: "added this from a template",
}


async def pasts_of(user_id: str, task_ids: Sequence[str]) -> dict[str, TaskPast]:
    """Return what already happened on each task, in three statements however many there are."""
    if not task_ids:
        return {}
    runs: defaultdict[str, list[TaskRunDocument]] = defaultdict(list)
    for run in await task_run_repository.recent_of(user_id, task_ids, each=STEPS_BEFORE + 1):
        runs[run.task_id].append(run)
    decided = await approval_ledger_repository.decided_by_task(user_id, task_ids)
    asks = {ask.task_id: ask for ask in await task_ask_repository.of_tasks(user_id, task_ids)}
    return {
        task_id: TaskPast(
            runs=runs[task_id],
            decided=decided.get(task_id, []),
            answered=asks[task_id].answered if task_id in asks else [],
            mail=asks[task_id].mail if task_id in asks else None,
        )
        for task_id in task_ids
    }


def story_of(task: TaskDocument, ask: TaskAsk, past: TaskPast) -> list[AskStep]:
    """Return the steps before an ask, oldest first: how it began, then the last few things that happened."""
    talk = talk_of(ask, past)
    since = [
        *(_run_step(run) for run in past.runs if _is_before(run.completed_at, ask.asked_at)),
        *_answer_steps(past.decided),
        *(step for step in past.answered if step not in talk),
    ]
    since.sort(key=lambda step: step.at or task.created_at)
    return [*_beginning(task, ask, past), *since[-STEPS_BEFORE:]]


def talk_of(ask: TaskAsk, past: TaskPast) -> list[AskStep]:
    """Return what was asked and answered about a result or an ask since it is there, oldest first.

    What was asked back on a question is part of how it came to be asked anew.
    """
    if ask.kind is TaskNeed.QUESTION:
        return []
    return [
        step
        for step in past.answered
        if step.is_talk and step.at is not None and step.at >= ask.asked_at
    ]


def _beginning(task: TaskDocument, ask: TaskAsk, past: TaskPast) -> list[AskStep]:
    if ask.mail is not None:
        others = len(ask.draft.replies) - 1 if ask.draft is not None else 0
        return [_heard(ask.mail, others=max(others, 0))]
    if past.mail is not None:
        return [_heard(past.mail, others=0)]
    did = _STARTED.get(task.origin) if task.origin is not None else None
    if did is None:
        return []
    said = task.body or task.title_they_wrote or task.title
    return [AskStep(by=StepBy.YOU, did=did, text=said, at=task.created_at)]


def _heard(mail: AskMail, *, others: int) -> AskStep:
    app = get_integration_by_id(mail.app)
    how = "emailed you" if mail.app == GMAIL_INTEGRATION_ID else "messaged you"
    where = f" on {app.name}" if app is not None and mail.app != GMAIL_INTEGRATION_ID else ""
    too = f"and {others} {'other' if others == 1 else 'others'} " if others else ""
    return AskStep(
        by=StepBy.THEM,
        name=mail.from_name,
        app=mail.app,
        did=f"{too}{how}{where}",
        said=mail.said,
        text=mail.body,
        at=mail.at,
    )


def _is_before(at: datetime | None, asked_at: datetime) -> bool:
    return at is not None and at < asked_at


def _run_step(run: TaskRunDocument) -> AskStep:
    told = (run.told or run.summary or "").strip()
    if run.status != "success" or not told:
        what = "stopped by you" if run.status == "stopped" else "couldn't finish"
        return AskStep(by=StepBy.GAIA, did=what, text=told or None, at=run.completed_at)
    line = clip_text(told.split("\n", 1)[0], _LINE_MAX_CHARS)
    return AskStep(
        by=StepBy.GAIA, did=line, text=told if told != line else None, at=run.completed_at
    )


def _answer_steps(decided: Iterable[ApprovalLedgerDocument]) -> list[AskStep]:
    """Return the user's answers, the ones given in one press as one step."""
    known = [(row.decided_at, row) for row in decided if row.decided_at is not None]
    known.sort(key=lambda each: (each[1].outcome != ApprovalOutcome.APPROVED, each[0]))
    steps: list[AskStep] = []
    for is_yes, same in groupby(known, key=lambda e: e[1].outcome == ApprovalOutcome.APPROVED):
        press: list[ApprovalLedgerDocument] = []
        last: datetime | None = None
        for at, row in same:
            if last is not None and at - last > _ONE_PRESS:
                steps.append(_answer_step(press, last, is_yes=is_yes))
                press = []
            press.append(row)
            last = at
        if press and last is not None:
            steps.append(_answer_step(press, last, is_yes=is_yes))
    return steps


def _answer_step(rows: list[ApprovalLedgerDocument], at: datetime, *, is_yes: bool) -> AskStep:
    are_mails = all(row.tool_name in GMAIL_SENDING_TOOLS for row in rows)
    if len(rows) == 1:
        what = rows[0].summary
    else:
        what = f"{len(rows)} {'emails' if are_mails else 'things'}"
    return AskStep(
        by=StepBy.YOU,
        did=f"said {'yes' if is_yes else 'no'} to {what}",
        text="\n".join(row.summary for row in rows) if len(rows) > 1 else None,
        at=at,
    )
