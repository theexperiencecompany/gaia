"""Reading tasks: the page's list, the panel and a task's runs."""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time

from app.config.settings import settings
from app.constants.tasks import (
    TASK_DONE_PAGE_SIZE,
    TASK_OPEN_MAX,
    TASK_RUNS_PAGE_SIZE,
    TaskNeed,
    TaskState,
)
from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_templates import task_template_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import (
    LatestRun,
    TaskAsk,
    TaskDocument,
    TaskParts,
    TaskProgress,
    TaskRunDocument,
    TaskTriggerDocument,
)
from app.schemas.tasks import (
    TaskAskResponse,
    TaskDetailResponse,
    TaskLatestRun,
    TaskListResponse,
    TaskResponse,
    TaskRunListResponse,
    TaskRunResponse,
    TaskTriggerResponse,
)
from app.services.tasks.errors import task_not_found
from app.services.tasks.run_steps import steps_of
from app.services.tasks.state import delivery_of, is_repeating, need_of, state_of
from app.utils.timezone import Timezone

_FAILED = "failed"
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
    """Return the open tasks and those finished today; every finished one too when asked.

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
    tasks = [*opened[:TASK_OPEN_MAX], *done[:TASK_DONE_PAGE_SIZE]]
    has_more = len(opened) + len(done) > len(tasks)
    if search is not None and (words := search.strip().lower()):
        in_checklist = await task_repository.whose_checklist_says([t.id for t in tasks], words)
        tasks = [t for t in tasks if words in t.title.lower() or t.id in in_checklist]
    return TaskListResponse(tasks=await rows_of(user_id, tasks, now), has_more=has_more)


@unit_of_work
async def get_task(user_id: str, task_id: str) -> TaskDetailResponse:
    """Return one task with everything its panel shows."""
    task = await require_task(user_id, task_id)
    now = datetime.now(UTC)
    children = await task_repository.list_children(user_id, task_id)
    parts = await _parts(user_id, [task, *children])
    row, *subtasks = [_row(each, parts, now) for each in (task, *children)]
    ask = parts.asks.get(task_id)
    return TaskDetailResponse(
        **row.model_dump(),
        body=task.body,
        checklist=await task_repository.checklist(task_id),
        subtasks=subtasks,
        related=await task_repository.related(user_id, task_id),
        notes=await task_repository.notes(task_id),
        ask=None
        if ask is None
        else TaskAskResponse(**ask.model_dump(exclude={"task_id", "asked_at"})),
        suggestion=task.suggestion,
        reads_only_from_apps=task.reads_only_from_apps,
        origin=task.origin,
        source_url=_source_url(task),
        conversation_id=await conversation_repository.find_task_conversation_id(user_id, task_id),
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


async def rows_of(
    user_id: str, tasks: Sequence[TaskDocument], now: datetime | None = None
) -> list[TaskResponse]:
    """Return tasks as the page lists them, where each stands now."""
    now = now or datetime.now(UTC)
    parts = await _parts(user_id, tasks)
    return [_row(task, parts, now) for task in tasks]


async def _parts(user_id: str, tasks: Sequence[TaskDocument]) -> TaskParts:
    """Read what every one of these tasks needs, one statement a kind however many there are."""
    ids = [task.id for task in tasks]
    return TaskParts(
        triggers=await task_trigger_repository.for_tasks(user_id, ids),
        apps=await task_repository.apps(user_id, ids, with_heard=True),
        asks=await asks_of(user_id),
        progress=await task_repository.progress(ids),
        runs=await task_run_repository.latest(user_id, ids),
        parents=await task_repository.titles(
            user_id, {task.parent_id for task in tasks if task.parent_id is not None}
        ),
    )


async def asks_of(user_id: str) -> dict[str, TaskAsk]:
    """Return what each task is asking: an approval before a question, since it is one press away."""
    asks = {
        wait.waiter_id: TaskAsk(
            task_id=wait.waiter_id,
            kind=TaskNeed.QUESTION,
            id=wait.id,
            prompt=wait.subject_name,
            choices=wait.choices,
            asked_at=wait.created_at,
        )
        for wait in await wait_repository.find_open(user_id, WaitCondition.QUESTION_ANSWERED)
        if wait.waiter is not WaiterKind.CHAT
    }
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


def _row(task: TaskDocument, parts: TaskParts, now: datetime) -> TaskResponse:
    triggers = parts.triggers.get(task.id, [])
    apps = parts.apps.get(task.id, [])
    ask = parts.asks.get(task.id)
    run = parts.runs.get(task.id)
    state = state_of(task, triggers, run, ask, now)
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
                "waiting_for",
                "pause_reason",
                "completed_at",
                "created_at",
            }
        ),
        state=state,
        needs=None if state is TaskState.DONE else need_of(task, triggers, apps, ask, now),
        is_repeating=is_repeating(triggers),
        parent_title=parts.parents.get(task.parent_id) if task.parent_id else None,
        delivery=delivery_of(task, triggers),
        triggers=[trigger_response(trigger) for trigger in triggers],
        apps=apps,
        progress=parts.progress.get(task.id, TaskProgress()),
        latest_run=None if run is None else _latest_run(task, run),
        run_count=0 if run is None else run.run_count,
    )


def _latest_run(task: TaskDocument, run: LatestRun) -> TaskLatestRun:
    return TaskLatestRun(
        **run.model_dump(exclude={"task_id", "run_count"}),
        is_unseen_failure=run.status == _FAILED and run.id != task.seen_run_id,
    )


def trigger_response(trigger: TaskTriggerDocument) -> TaskTriggerResponse:
    """Render a trigger for the page, its gate as the one line the user reads."""
    gate = trigger.gate
    return TaskTriggerResponse(
        **trigger.model_dump(
            include=set(TaskTriggerResponse.model_fields) - {"only_if", "webhook_url"}
        ),
        only_if=gate.display_condition if gate is not None and gate.enabled else None,
        webhook_url=_WEBHOOK_URL.format(host=settings.HOST, token=trigger.webhook.path_token)
        if trigger.webhook is not None
        else None,
    )


def _run(run: TaskRunDocument) -> TaskRunResponse:
    return TaskRunResponse(
        **run.model_dump(include=set(TaskRunResponse.model_fields) - {"calls"}),
        calls=steps_of(run.trace),
    )


def _source_url(task: TaskDocument) -> str | None:
    if task.external_ref_source is not ExternalRefSource.GMAIL_THREAD:
        return None
    return _GMAIL_THREAD_URL.format(thread_id=task.external_ref_id)
