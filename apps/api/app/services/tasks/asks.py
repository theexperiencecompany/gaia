"""What waits for the user on their tasks: one ask a task, in the words the list, the page and a message all show."""

from collections.abc import Sequence
from datetime import datetime, tzinfo

from app.constants.tasks import AskGroup, TaskFlag, TaskNeed
from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.waits import wait_repository
from app.models.task_ask_models import AskDraft, KeptAsk
from app.models.task_models import TaskApp, TaskAsk, TaskDocument
from app.models.wait_models import WaitDocument
from app.schemas.tasks import TaskAskResponse
from app.services.tasks.jobs.mail_thread.timing import nudge_at

#: What happened and what the user is asked, where only code can know it; {app} is the app it needs.
_TO_PUT_RIGHT = {
    TaskNeed.RECONNECT: ("GAIA was signed out of {app}.", "Sign in to {app} again?"),
    TaskNeed.CONNECT: ("This needs {app}, which isn't connected.", "Connect {app}?"),
    TaskNeed.BLIND: ("GAIA can't see what this watches any more.", "Change where it looks?"),
    TaskNeed.BROKEN_LINK: ("The task this waited for was deleted.", "Choose when it starts?"),
}
_UNNAMED_APP = "an app it uses"
_AFTER_A_MAIL = "If {name} hasn't answered by {day}, I'll remind you."


async def asks_of(user_id: str, now: datetime) -> dict[str, TaskAsk]:
    """Return what each task is asking: an approval first, since it is one press away, then a question, then a mail to send."""
    kept = await task_ask_repository.of_open_tasks(user_id)
    put_off = {id_ for id_, ask in kept.items() if ask.remind_at and ask.remind_at > now}
    asks = {
        id_: _of_draft(ask)
        for id_, ask in kept.items()
        if ask.draft is not None and ask.send_at is None and id_ not in put_off
    }
    for wait in await wait_repository.find_open(user_id, WaitCondition.QUESTION_ANSWERED):
        if wait.waiter is not WaiterKind.CHAT and wait.waiter_id not in put_off:
            asks[wait.waiter_id] = _of_question(wait, kept.get(wait.waiter_id))
    for task_id, approval in (await approval_ledger_repository.pending_by_task(user_id)).items():
        asks[task_id] = TaskAsk(
            task_id=task_id,
            kind=TaskNeed.APPROVAL,
            id=approval.approval_id,
            prompt=approval.summary,
            preview=approval.preview or None,
            asked_at=approval.created_at,
        )
    return asks


def _of_draft(ask: KeptAsk) -> TaskAsk:
    if ask.created_at is None:
        raise ValueError(f"the ask of task {ask.task_id} has no time")
    return TaskAsk(
        task_id=ask.task_id,
        kind=TaskNeed.DRAFT,
        id=ask.task_id,
        prompt=ask.question,
        asked_at=ask.created_at,
        happened=ask.happened,
        because=ask.because,
        mail=ask.mail,
        facts=ask.facts,
        draft=ask.draft,
        problem=ask.problem,
    )


def _of_question(wait: WaitDocument, kept: KeptAsk | None) -> TaskAsk:
    """Return an open question, with what happened when that was kept for this very question."""
    about = kept if kept is not None and kept.question == wait.subject_name else None
    asked = TaskAsk(
        task_id=wait.waiter_id,
        kind=TaskNeed.QUESTION,
        id=wait.id,
        prompt=wait.subject_name,
        choices=wait.choices,
        asked_at=wait.created_at,
    )
    if about is None:
        return asked
    return asked.model_copy(
        update={
            "happened": about.happened,
            "because": about.because,
            "mail": about.mail,
            "facts": about.facts,
        }
    )


def shown_ask(
    task: TaskDocument,
    need: TaskNeed | None,
    ask: TaskAsk | None,
    apps: Sequence[TaskApp],
    zone: tzinfo,
    now: datetime,
) -> TaskAskResponse | None:
    """Return what waits for the user on a task as it is shown; None when nothing does."""
    if need is None:
        return None
    if ask is None or ask.kind is not need:
        happened, question = _TO_PUT_RIGHT[need]
        app = _app_in_the_way(apps)
        return TaskAskResponse(
            kind=need,
            group=AskGroup.FIX,
            id=task.id,
            happened=happened.format(app=app),
            prompt=question.format(app=app),
            choices=[],
        )
    return TaskAskResponse(
        **ask.model_dump(exclude={"task_id", "asked_at"}),
        group=_group_of(task, need),
        after=_after(ask.draft, zone, now) if ask.draft is not None else None,
    )


def _group_of(task: TaskDocument, need: TaskNeed) -> AskGroup:
    if need is not TaskNeed.DRAFT:
        return AskGroup.DECIDE
    went_quiet = TaskFlag.WAITING_FOR_REPLY in task.flags
    return AskGroup.FOLLOW_UP if went_quiet else AskGroup.REPLY


def _app_in_the_way(apps: Sequence[TaskApp]) -> str:
    """Name the app the task cannot reach: one that signed GAIA out before one never connected."""
    missing = sorted((app for app in apps if not app.is_connected), key=lambda a: not a.is_expired)
    return missing[0].name if missing else _UNNAMED_APP


def _after(draft: AskDraft, zone: tzinfo, now: datetime) -> str:
    """Say what GAIA does once the mail is out, as code will do it."""
    return _AFTER_A_MAIL.format(name=draft.call_name, day=f"{nudge_at(now, now, zone):%A}")
