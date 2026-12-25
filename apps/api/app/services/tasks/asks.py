"""What waits for the user on their tasks: one ask a task, in the words the list, the page and a message all show."""

from collections.abc import Sequence
from datetime import datetime, tzinfo

from app.config.oauth_config import get_integration_by_id
from app.constants.tasks import AskGroup, TaskFlag, TaskNeed
from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.waits import wait_repository
from app.models.hil_models import ApprovalLedgerDocument
from app.models.task_ask_models import AskDraft, KeptAsk
from app.models.task_models import TaskApp, TaskAsk, TaskDocument
from app.models.wait_models import WaitDocument
from app.schemas.tasks import TaskAskResponse
from app.services.conversation.work_log import logged_request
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
        asks[task_id] = await _of_approval(task_id, approval)
    return asks


async def _of_approval(task_id: str, approval: ApprovalLedgerDocument) -> TaskAsk:
    """Return a call GAIA stopped at, as its card in the chat describes it."""
    asked = await logged_request(approval.conversation_id, approval.user_id, approval.approval_id)
    return TaskAsk(
        task_id=task_id,
        kind=TaskNeed.APPROVAL,
        id=approval.approval_id,
        prompt=f"{approval.summary}?",
        details=asked.description.details if asked is not None else [],
        asked_at=approval.created_at,
    )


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
        commits=ask.commits,
        problem=ask.problem,
    )


def _of_question(wait: WaitDocument, kept: KeptAsk | None) -> TaskAsk:
    """Return an open question; in its short words when those were kept for this very one.

    One a sign-in answers is asked as that sign-in, however the run worded it.
    """
    app = get_integration_by_id(wait.connects_integration) if wait.connects_integration else None
    if app is not None:
        happened, question = _TO_PUT_RIGHT[TaskNeed.CONNECT]
        return TaskAsk(
            task_id=wait.waiter_id,
            kind=TaskNeed.CONNECT,
            id=wait.id,
            happened=happened.format(app=app.name),
            prompt=question.format(app=app.name),
            asked_at=wait.created_at,
            connects=app.id,
        )
    about = kept if kept is not None and kept.question in wait.subject_name else None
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
            "prompt": about.question,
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
        name = app.name if app is not None else _UNNAMED_APP
        return TaskAskResponse(
            kind=need,
            group=AskGroup.FIX,
            id=task.id,
            happened=happened.format(app=name),
            prompt=question.format(app=name),
            connects=app.integration_id if app is not None else None,
            choices=[],
        )
    return TaskAskResponse(
        **ask.model_dump(exclude={"task_id", "asked_at"}),
        group=_group_of(task, ask),
        after=_after(ask.draft, zone, now) if ask.draft is not None else None,
    )


def _group_of(task: TaskDocument, ask: TaskAsk) -> AskGroup:
    if ask.kind is TaskNeed.CONNECT:
        return AskGroup.FIX
    if ask.kind is TaskNeed.DRAFT and TaskFlag.WAITING_FOR_REPLY in task.flags:
        return AskGroup.FOLLOW_UP
    is_plain_reply = ask.kind is TaskNeed.DRAFT and not ask.commits
    return AskGroup.REPLY if is_plain_reply else AskGroup.DECIDE


def _app_in_the_way(apps: Sequence[TaskApp]) -> TaskApp | None:
    """Return the app the task cannot reach: one that signed GAIA out before one never connected."""
    missing = (app for app in apps if not app.is_connected)
    return min(missing, key=lambda app: not app.is_expired, default=None)


def _after(draft: AskDraft, zone: tzinfo, now: datetime) -> str:
    """Say what GAIA does once the mail is out, as code will do it."""
    return _AFTER_A_MAIL.format(name=draft.call_name, day=f"{nudge_at(now, now, zone):%A}")
