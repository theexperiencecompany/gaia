"""What waits for the user on their tasks: one ask a task, in the words the list, the page and a message all show."""

from collections.abc import Sequence
from datetime import datetime, tzinfo

from app.config.oauth_config import get_integration_by_id, get_integration_by_tool_slug
from app.constants.browser import SUBMIT_COST_ARGUMENT
from app.constants.hil import GMAIL_SENDING_TOOLS
from app.constants.hil_descriptions import COST_LABELS
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.tasks import READ_WITHIN, AskGroup, TaskFlag, TaskNeed
from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.put_off_asks import put_off_ask_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.waits import wait_repository
from app.models.conversation_log_models import ApprovalRequested
from app.models.hil_models import ApprovalLedgerDocument
from app.models.step_cost_models import StepCost
from app.models.task_ask_models import AskAction, AskCost, AskDraft, KeptAsk, PutOffAsk
from app.models.task_models import (
    AskElsewhere,
    TaskApp,
    TaskAsk,
    TaskDocument,
    TaskTriggerDocument,
    TaskWatch,
)
from app.models.wait_models import WaitDocument
from app.schemas.tasks import TaskAskResponse
from app.services.browser.step_cost import over, stands_in
from app.services.conversation.work_log import logged_requests
from app.services.hil.fingerprint import canonical_digest
from app.services.hil.second_try import name_on
from app.services.tasks.ask_files import shown_files, shown_made
from app.services.tasks.jobs.mail_thread.timing import nudge_at
from app.services.tasks.state import longest_blind
from app.services.tasks.undelivered import asks_about_mails, sent_again

#: What happened and what the user is asked, where only code can know it; {what} is the task, {app} the app it needs.
_TO_PUT_RIGHT = {
    TaskNeed.RECONNECT: ("GAIA was signed out of {app}.", "Sign in to {app} again?"),
    TaskNeed.CONNECT: ("{what} needs {app}, which isn't connected.", "Connect {app}?"),
    TaskNeed.BROKEN_LINK: ("The task {what} waited for was deleted.", "Choose when it starts?"),
}
_UNNAMED_APP = "an app it uses"
#: A watch that can't see its source, and why when it is known.
_BLIND = "GAIA can't see {label} right now."
_BLIND_BECAUSE = "{why}. GAIA keeps trying."
_LOOK_ELSEWHERE = "Where should I look?"
_WATCH_THERE = "Watch it on {site} instead?"
#: The same for several calls a task stopped at.
_MANY_MAILS = ("{count} emails are ready to send.", "Check them?")
_MANY_THINGS = ("GAIA wants to do {count} things.", "Check them?")
_AFTER_A_MAIL = "If {name} hasn't answered by {day}, I'll remind you."


async def asks_of(user_id: str, now: datetime) -> dict[str, TaskAsk]:
    """Return what each task is asking: an approval first, since it is one press away, then a question, then the rest."""
    kept = await task_ask_repository.of_open_tasks(user_id)
    asks = {
        id_: _of_draft(ask)
        for id_, ask in kept.items()
        if ask.draft is not None and ask.send_at is None
    }
    for id_, ask in (await task_ask_repository.to_read(user_id, now - READ_WITHIN)).items():
        asks[id_] = _of_result(ask)
    pending = await approval_ledger_repository.pending_by_task(user_id)
    undelivered = await asks_about_mails(user_id, pending)
    asks |= undelivered
    for wait in await wait_repository.find_open(user_id, WaitCondition.QUESTION_ANSWERED):
        if wait.waiter is not WaiterKind.CHAT and not wait.is_answered(now):
            asks[wait.waiter_id] = _of_question(wait, kept.get(wait.waiter_id), now)
    for task_id, approvals in pending.items():
        ask = await _of_approvals(task_id, approvals)
        mails = undelivered.get(task_id)
        asks[task_id] = ask if mails is None else sent_again(ask, mails)
    put_off = await put_off_ask_repository.of_user(user_id, now)
    return {id_: ask for id_, ask in asks.items() if not is_put_off(ask, put_off.get(id_))}


def digest_of(ask: TaskAsk | TaskAskResponse) -> str:
    """Return a digest of what exactly is asked: it changes when a task asks anything else, not when it words it anew."""
    return canonical_digest(
        {
            "kind": ask.kind.value,
            "id": ask.id,
            "actions": sorted(action.id for action in ask.actions),
            "result": ask.result,
        }
    )


def is_put_off(ask: TaskAsk | TaskAskResponse, put_off: PutOffAsk | None) -> bool:
    """Whether this very ask is the one the user left for later."""
    return put_off is not None and put_off.asked == digest_of(ask)


async def _of_approvals(task_id: str, approvals: Sequence[ApprovalLedgerDocument]) -> TaskAsk:
    """Return the calls GAIA stopped at as one ask, each as its card in the chat describes it."""
    oldest = approvals[0]
    asked: dict[str, ApprovalRequested] = {}
    for chat_id, ids in _by_chat(approvals).items():
        asked |= await logged_requests(chat_id, oldest.user_id, ids)
    happened, prompt = None, f"{oldest.summary}?"
    if len(approvals) > 1:
        are_mails = all(each.tool_name in GMAIL_SENDING_TOOLS for each in approvals)
        happened, prompt = _MANY_MAILS if are_mails else _MANY_THINGS
        happened = happened.format(count=len(approvals))
    actions = [_action(each, asked.get(each.approval_id)) for each in approvals]
    return TaskAsk(
        task_id=task_id,
        kind=TaskNeed.APPROVAL,
        id=oldest.approval_id,
        happened=happened,
        prompt=prompt,
        actions=actions,
        asked_at=oldest.created_at,
        app=_app_of(actions),
    )


def _action(row: ApprovalLedgerDocument, asked: ApprovalRequested | None) -> AskAction:
    app = get_integration_by_tool_slug(row.tool_name)
    acts_in = app.id if app is not None else None
    if asked is None:
        return AskAction(id=row.approval_id, headline=row.summary, app=acts_in)
    said, cost = asked.description, _cost_of(row)
    return AskAction(
        id=row.approval_id,
        headline=row.summary,
        app=acts_in,
        name=name_on(said),
        to=said.to,
        about=said.about,
        details=[each for each in said.details if cost is None or each.label not in COST_LABELS],
        cost=cost,
        files=shown_files(row, said.files),
    )


def _cost_of(row: ApprovalLedgerDocument) -> AskCost | None:
    """Return what a call pays, when it does."""
    kept = row.args.get(SUBMIT_COST_ARGUMENT)
    if kept is None:
        return None
    return AskCost(**StepCost.model_validate(kept).model_dump())


def _app_of(actions: Sequence[AskAction]) -> str | None:
    """Return the one app these act in; None when they act in several, or in none of the user's."""
    ids = {action.app for action in actions}
    return ids.pop() if len(ids) == 1 else None


def _by_chat(approvals: Sequence[ApprovalLedgerDocument]) -> dict[str, list[str]]:
    chats: dict[str, list[str]] = {}
    for each in approvals:
        chats.setdefault(each.conversation_id, []).append(each.approval_id)
    return chats


def _of_draft(ask: KeptAsk) -> TaskAsk:
    return TaskAsk(
        task_id=ask.task_id,
        kind=TaskNeed.DRAFT,
        id=ask.task_id,
        prompt=ask.question,
        asked_at=ask.created_at,
        happened=ask.happened,
        because=ask.because,
        mail=ask.mail,
        app=ask.mail.app if ask.mail is not None else GMAIL_INTEGRATION_ID,
        facts=ask.facts,
        draft=ask.draft,
        commits=ask.commits,
        found=ask.found,
        problem=ask.problem,
    )


def _of_result(ask: KeptAsk) -> TaskAsk:
    return TaskAsk(
        task_id=ask.task_id,
        kind=TaskNeed.READ,
        id=ask.task_id,
        prompt=ask.question,
        asked_at=ask.created_at,
        happened=ask.happened,
        result=ask.result,
        files=shown_made(ask.files),
    )


def _of_question(wait: WaitDocument, kept: KeptAsk | None, now: datetime) -> TaskAsk:
    """Return an open question; in its short words when those were kept for this very one.

    One a sign-in answers is asked as that sign-in, however the run worded it.
    """
    app = get_integration_by_id(wait.connects_integration) if wait.connects_integration else None
    if app is not None:
        happened, question = _to_put_right(TaskNeed.CONNECT, "This", app.name)
        return TaskAsk(
            task_id=wait.waiter_id,
            kind=TaskNeed.CONNECT,
            id=wait.id,
            happened=happened,
            prompt=question,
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
        answer_by=wait.answer_by,
        is_missed=wait.is_missed(now),
        asked_back=wait.asked_back,
    )
    if about is None:
        return asked
    return asked.model_copy(
        update={
            "prompt": about.question,
            "happened": about.happened,
            "because": about.because,
            "mail": about.mail,
            "app": about.mail.app if about.mail is not None else None,
            "facts": about.facts,
            "found": about.found,
            "options": about.options,
            "takes_minutes": about.takes_minutes,
            "files": shown_made(about.files),
        }
    )


def shown_fix(
    task: TaskDocument,
    need: TaskNeed,
    apps: Sequence[TaskApp],
    triggers: Sequence[TaskTriggerDocument],
) -> TaskAskResponse:
    """Return what the user has to put right before a task can go on, as it is shown."""
    app = _app_in_the_way(apps)
    because, elsewhere = None, None
    lost = longest_blind(triggers)
    if need is TaskNeed.BLIND and lost is not None:
        _, watch = lost
        happened, because = _out_of_sight(watch)
        elsewhere = _elsewhere(watch)
        question = (
            _LOOK_ELSEWHERE if elsewhere is None else _WATCH_THERE.format(site=elsewhere.site)
        )
    else:
        name = app.name if app is not None else _UNNAMED_APP
        happened, question = _to_put_right(need, _quoted(task), name)
    return TaskAskResponse(
        kind=need,
        group=AskGroup.FIX,
        id=task.id,
        happened=happened,
        prompt=question,
        because=because,
        connects=app.integration_id if app is not None else None,
        choices=[],
        elsewhere=elsewhere,
    )


def _to_put_right(need: TaskNeed, what: str, app: str) -> tuple[str, str]:
    happened, question = _TO_PUT_RIGHT[need]
    return happened.format(what=what, app=app), question.format(app=app)


def _quoted(task: TaskDocument) -> str:
    return f"“{task.title}”"


def _out_of_sight(watch: TaskWatch) -> tuple[str, str | None]:
    """Say which source a watch can't see, then why."""
    happened = _BLIND.format(label=watch.source.label)
    if watch.blind_why is None:
        return happened, None
    why = watch.blind_why.removesuffix(".")
    return happened, _BLIND_BECAUSE.format(why=why[:1].upper() + why[1:])


def _elsewhere(watch: TaskWatch) -> AskElsewhere | None:
    """Return where the same was found, for the user to choose; None when it stands nowhere else."""
    offer = watch.offer
    if offer is None or offer.source.url is None:
        return None
    return AskElsewhere(site=offer.source.place, url=offer.source.url, reads=offer.reads)


def shown_ask(task: TaskDocument, ask: TaskAsk, zone: tzinfo, now: datetime) -> TaskAskResponse:
    """Return what a task asks of the user as it is shown, in a list that names no task beside it."""
    app = get_integration_by_id(ask.connects) if ask.connects else None
    happened = (
        ask.happened if app is None else _to_put_right(TaskNeed.CONNECT, _quoted(task), app.name)[0]
    )
    return TaskAskResponse(
        **ask.model_dump(exclude={"happened", "actions"}),
        actions=[_against_the_limit(action, task) for action in ask.actions],
        happened=happened,
        group=_group_of(task, ask),
        after=_after(ask.draft, zone, now) if ask.draft is not None else None,
    )


def _against_the_limit(action: AskAction, task: TaskDocument) -> AskAction:
    """Say how far a payment goes past the most the user said, when what they gave the task does say that."""
    cost = action.cost
    if cost is None or cost.limit is None:
        return action
    is_theirs = stands_in(cost.limit, [task.title, *(task.body or "").splitlines()])
    past = over(cost.total, cost.limit) if is_theirs else None
    return action.model_copy(update={"cost": cost.model_copy(update={"over": past})})


def _group_of(task: TaskDocument, ask: TaskAsk) -> AskGroup:
    if ask.is_missed:
        return AskGroup.MISSED
    if ask.kind in (TaskNeed.CONNECT, TaskNeed.UNDELIVERED):
        return AskGroup.FIX
    if ask.kind is TaskNeed.READ:
        return AskGroup.LOOK
    if ask.kind is TaskNeed.DRAFT and TaskFlag.WAITING_FOR_REPLY in task.flags:
        return AskGroup.FOLLOW_UP
    is_plain_reply = ask.kind is TaskNeed.DRAFT and not ask.commits
    return AskGroup.REPLY if is_plain_reply else AskGroup.DECIDE


def _app_in_the_way(apps: Sequence[TaskApp]) -> TaskApp | None:
    """Return the app the task cannot reach: one that signed GAIA out before one never connected."""
    missing = (app for app in apps if not app.is_connected)
    return min(missing, key=lambda app: not app.is_expired, default=None)


def _after(draft: AskDraft, zone: tzinfo, now: datetime) -> str | None:
    """Say what GAIA does once the mail is out, as code will do it; None for a reply to many, which ends there."""
    if draft.replies:
        return None
    return _AFTER_A_MAIL.format(name=draft.call_name, day=f"{nudge_at(now, now, zone):%A}")
