"""Reading tasks: the page's list, the panel and a task's runs."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time

from app.config.settings import settings
from app.constants.task_work import TaskCompleter
from app.constants.tasks import (
    LET_GO_SHOWN_FOR,
    READ_WITHIN,
    SEND_HOLD,
    TASK_CHAT_BUSY_WAIT,
    TASK_DONE_PAGE_SIZE,
    TASK_OPEN_MAX,
    TASK_RUNS_PAGE_SIZE,
    USAGE_TO_BE_BACK,
    TaskNeed,
    TaskState,
)
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.put_off_asks import put_off_ask_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_templates import task_template_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.memory.user_time import resolve_user_timezone
from app.models.external_ref_models import ExternalRefSource
from app.models.task_ask_models import KeptAsk
from app.models.task_models import (
    TaskDocument,
    TaskParts,
    TaskPast,
    TaskProgress,
    TaskRunDocument,
    TaskTriggerDocument,
)
from app.schemas.tasks import (
    TaskAskResponse,
    TaskDetailResponse,
    TaskGoingOut,
    TaskLatestRun,
    TaskListResponse,
    TaskResponse,
    TaskRunListResponse,
    TaskRunResponse,
    TaskTriggerResponse,
)
from app.services.cost_budget import usage_back_at
from app.services.tasks.ask_ways import times_from, ways_of
from app.services.tasks.asks import asks_of, is_put_off, shown_ask, shown_fix
from app.services.tasks.errors import task_not_found
from app.services.tasks.failure import failure_of
from app.services.tasks.run_steps import steps_of
from app.services.tasks.state import (
    APP_NEEDS,
    RUNNING,
    closes_at,
    delivery_of,
    is_repeating,
    need_of,
    state_of,
)
from app.services.tasks.story import pasts_of, story_of, talk_of
from app.utils.timezone import Timezone

_WEBHOOK_URL = "{host}/api/v1/webhook/task/{token}"
_GMAIL_THREAD_URL = "https://mail.google.com/mail/u/0/#all/{thread_id}"


def user_today(timezone: str) -> date:
    """Return today's date where the user is."""
    return datetime.now(Timezone.parse_strict(timezone).tzinfo).date()


def start_of(day: date, timezone: str) -> datetime:
    """Return when a day begins where the user is."""
    zone = Timezone.parse_strict(timezone).tzinfo
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)


@unit_of_work
async def list_tasks(
    user_id: str,
    timezone: str,
    *,
    search: str | None = None,
    done_before: datetime | None = None,
    include_done: bool = False,
) -> TaskListResponse:
    """Return the open tasks, those finished today, and those unread or let go lately; every finished one when asked.

    done_before pages back through finished tasks alone. A search covers finished ones as well.
    """
    now = datetime.now(UTC)
    every_done = include_done or search is not None or done_before is not None
    done = await task_repository.list_done(
        user_id,
        limit=TASK_DONE_PAGE_SIZE + 1,
        since=None if every_done else start_of(user_today(timezone), timezone),
        before=done_before,
    )
    opened = (
        []
        if done_before is not None
        else await task_repository.list_open(user_id, limit=TASK_OPEN_MAX + 1)
    )
    has_more = len(opened) > TASK_OPEN_MAX or len(done) > TASK_DONE_PAGE_SIZE
    tasks = [*opened[:TASK_OPEN_MAX], *done[:TASK_DONE_PAGE_SIZE]]
    if done_before is None:
        listed = {task.id for task in tasks}
        kept_in_sight = [
            *await task_repository.list_unread(user_id, now - READ_WITHIN),
            *await task_repository.list_let_go(user_id, now - LET_GO_SHOWN_FOR),
        ]
        tasks += [task for task in kept_in_sight if task.id not in listed]
    if search is not None and (words := search.strip().lower()):
        in_checklist = await task_repository.whose_checklist_says([t.id for t in tasks], words)
        tasks = [t for t in tasks if words in t.title.lower() or t.id in in_checklist]
    return TaskListResponse(
        tasks=await rows_of(user_id, tasks, now),
        has_more=has_more,
        # Said once, on top of the page.
        usage_back_at=await usage_back_at(user_id) if done_before is None else None,
    )


@unit_of_work
async def get_task(user_id: str, task_id: str) -> TaskDetailResponse:
    """Return one task with everything its panel shows."""
    task = await require_task(user_id, task_id)
    now = datetime.now(UTC)
    children = await task_repository.list_children(user_id, task_id)
    parts = await _parts(user_id, [task, *children], now)
    row, *subtasks = [_row(each, parts, now) for each in (task, *children)]
    return TaskDetailResponse(
        **row.model_dump(),
        body=task.body,
        checklist=await task_repository.checklist(task_id),
        subtasks=subtasks,
        related=await task_repository.related(user_id, task_id),
        notes=await task_repository.notes(task_id),
        suggestion=task.suggestion,
        reads_only_from_apps=task.reads_only_from_apps,
        origin=task.origin,
        source_url=_source_url(task),
        last_answer=task.last_answer,
        conversation_id=await conversation_repository.find_task_conversation_id(user_id, task_id),
        is_inbox=task.external_ref_source is ExternalRefSource.INBOX_DESK,
        is_published=await task_template_repository.published_by(user_id, task_id) is not None,
    )


async def list_runs(
    user_id: str, task_id: str, *, before: datetime | None = None
) -> TaskRunListResponse:
    """Return a page of the task's runs, newest first."""
    await require_task(user_id, task_id)
    runs = await task_run_repository.page(
        user_id, task_id, limit=TASK_RUNS_PAGE_SIZE + 1, before=before
    )
    page = runs[:TASK_RUNS_PAGE_SIZE]
    return TaskRunListResponse(
        runs=[_run(run) for run in page],
        next_before=page[-1].started_at if len(runs) > len(page) else None,
    )


async def require_task(user_id: str, task_id: str) -> TaskDocument:
    """Return the user's task, or refuse the request."""
    task = await task_repository.get(task_id, user_id=user_id)
    if task is None:
        raise task_not_found(task_id)
    return task


async def ask_of(user_id: str, task_id: str) -> TaskAskResponse | None:
    """Return what a task asks now, as its page shows it; None when it asks nothing or is gone."""
    task = await task_repository.get(task_id, user_id=user_id)
    if task is None:
        return None
    [row] = await rows_of(user_id, [task])
    return row.ask


async def rows_of(
    user_id: str, tasks: Sequence[TaskDocument], now: datetime | None = None
) -> list[TaskResponse]:
    """Return tasks as the page lists them, where each stands now."""
    now = now or datetime.now(UTC)
    parts = await _parts(user_id, tasks, now)
    return [_row(task, parts, now) for task in tasks]


async def _parts(user_id: str, tasks: Sequence[TaskDocument], now: datetime) -> TaskParts:
    """Read what every one of these tasks needs, one statement a kind however many there are."""
    ids = [task.id for task in tasks]
    asks = await asks_of(user_id, now)
    goes_on = await task_event_repository.answered_tasks(ids)
    # A chat that is busy is free by then; an answer that waits longer waits for AI usage.
    out_of_usage = {each for each, at in goes_on.items() if at > now + TASK_CHAT_BUSY_WAIT}
    zone = (await resolve_user_timezone(user_id)).tzinfo
    runs = await task_run_repository.latest(user_id, ids)
    at_it = [run.id for run in runs.values() if run.status == RUNNING]
    return TaskParts(
        triggers=await task_trigger_repository.for_tasks(user_id, ids),
        apps=await task_repository.apps(user_id, ids, with_heard=True),
        asks=asks,
        answered=await wait_repository.answered_tasks(user_id)
        | await approval_ledger_repository.answered_tasks(user_id)
        | (goes_on.keys() - out_of_usage),
        out_of_usage=out_of_usage,
        given_back=await task_event_repository.given_back(ids),
        pasts=await pasts_of(user_id, [task.id for task in tasks if task.id in asks]),
        # A yes is held for less than this and has an undo of its own, so these are GAIA's alone.
        going_out=await task_ask_repository.going_out(user_id, now + SEND_HOLD),
        zone=zone,
        put_off=await put_off_ask_repository.of_user(user_id, now),
        times=times_from(now.astimezone(zone)),
        progress=await task_repository.progress(ids),
        runs=runs,
        carrying_out=await approval_ledger_repository.carried_out(at_it) if at_it else {},
        parents=await task_repository.titles(
            user_id, {task.parent_id for task in tasks if task.parent_id is not None}
        ),
    )


def _row(task: TaskDocument, parts: TaskParts, now: datetime) -> TaskResponse:
    triggers = parts.triggers.get(task.id, [])
    apps = parts.apps.get(task.id, [])
    ask = parts.asks.get(task.id)
    run = parts.runs.get(task.id)
    later = parts.put_off.get(task.id)
    is_at_it = task.id in parts.answered or (run is not None and run.status == RUNNING)
    if is_at_it and ask is not None and ask.kind is TaskNeed.UNDELIVERED:
        # GAIA is looking for another address, so it does not ask for one yet.
        ask = None
    state = state_of(
        task,
        triggers,
        run,
        now,
        is_held=ask is not None or later is not None or task.id in parts.out_of_usage,
        is_answered=task.id in parts.answered,
    )
    is_done_for_now = state is TaskState.DONE and task.completed_at is None
    needs = None if is_done_for_now else need_of(task, triggers, apps, ask, now)
    if is_at_it and ask is None and needs in APP_NEEDS:
        # They said to do without the app, and GAIA is changing the task for that.
        needs = None
    shown = None
    if ask is not None and ask.kind is needs:
        past = parts.pasts.get(task.id, TaskPast())
        shown = shown_ask(task, ask, parts.zone, now).model_copy(
            update={"story": story_of(task, ask, past), "talk": talk_of(ask, past)}
        )
    elif needs is not None:
        fix = shown_fix(task, needs, apps, triggers)
        shown = None if is_put_off(fix, later) else fix
    if shown is not None:
        ways = ways_of(shown, is_repeating=is_repeating(triggers), times=parts.times)
        shown = shown.model_copy(update={"ways": ways})
    return TaskResponse(
        **task.model_dump(
            include={
                "id",
                "title",
                "assignee",
                "priority",
                "is_reminder",
                "parent_id",
                "due_on",
                "due_time",
                "due_at",
                "delivery_channel",
                "icon",
                "icon_color",
                "flags",
                "pause_reason",
                "completed_at",
                "created_at",
            }
        ),
        state=state,
        needs=needs,
        ask=shown,
        waiting_for=USAGE_TO_BE_BACK if task.id in parts.out_of_usage else task.waiting_for,
        asks_again_at=later.until if later is not None and shown is None else None,
        going_out=_going_out(parts.going_out.get(task.id)),
        is_repeating=is_repeating(triggers),
        parent_title=parts.parents.get(task.parent_id) if task.parent_id else None,
        delivery=delivery_of(task, triggers),
        triggers=[trigger_response(trigger) for trigger in triggers],
        apps=apps,
        progress=parts.progress.get(task.id, TaskProgress()),
        latest_run=None if run is None else TaskLatestRun(**run.model_dump()),
        failure=None
        if state is TaskState.RUNNING
        else failure_of(task, triggers, run, parts.given_back.get(task.id)),
        run_count=0 if run is None else run.run_count,
        carrying_out=None if run is None else parts.carrying_out.get(run.id),
        closes_at=closes_at(task),
        is_tidied=task.completed_by is TaskCompleter.SYSTEM and task.tidy_asked_at is not None,
    )


def _going_out(ask: KeptAsk | None) -> TaskGoingOut | None:
    if ask is None or ask.draft is None or ask.send_at is None:
        return None
    return TaskGoingOut(to=ask.draft.call_name, body=ask.draft.body, at=ask.send_at)


def trigger_response(trigger: TaskTriggerDocument) -> TaskTriggerResponse:
    """Render a trigger for the page, its gate as the one line the user reads."""
    gate = trigger.gate
    return TaskTriggerResponse(
        **trigger.model_dump(),
        only_if=gate.display_condition if gate is not None and gate.enabled else None,
        webhook_url=_WEBHOOK_URL.format(host=settings.HOST, token=trigger.webhook.path_token)
        if trigger.webhook is not None
        else None,
    )


def _run(run: TaskRunDocument) -> TaskRunResponse:
    return TaskRunResponse(
        **run.model_dump(exclude={"summary"}),
        summary=run.told or run.summary,
        calls=steps_of(run.trace),
    )


def _source_url(task: TaskDocument) -> str | None:
    if task.external_ref_source is not ExternalRefSource.GMAIL_THREAD:
        return None
    return _GMAIL_THREAD_URL.format(thread_id=task.external_ref_id)
