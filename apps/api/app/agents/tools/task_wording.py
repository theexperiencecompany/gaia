"""How the task tools show tasks to the model: short, in the user's own time."""

from collections.abc import Mapping
from datetime import date, datetime, time, tzinfo

from app.constants.tasks import TaskAssignee
from app.db.vector.task_vectors import TaskMatch
from app.models.task_models import TaskNote
from app.schemas.tasks import TaskDetailResponse, TaskResponse, TaskTriggerResponse
from app.services.storage._vfs_common import folder_name
from app.utils.timezone import Timezone

_ROW = (
    "id",
    "title",
    "assignee",
    "state",
    "needs",
    "is_reminder",
    "due_on",
    "due_time",
    "flags",
    "waiting_for",
    "pause_reason",
    "parent_id",
    "parent_title",
    "completed_at",
)
_TRIGGER = (
    "id",
    "kind",
    "set_by",
    "status",
    "run_at",
    "cron",
    "every_weeks",
    "weeks_from",
    "timezone",
    "next_fire_at",
    "trigger_name",
    "after_task_id",
    "only_if",
    "max_fires",
    "expires_at",
    "webhook_url",
)
_RUN = ("status", "started_at", "summary")
_FAILURE = ("why", "after", "after_at")

#: A task as a tool shows it: only what it has.
Shown = dict[str, object]


def folder_of(task_id: str, title: str) -> str:
    """Return where GAIA's notes about a task are."""
    return f"/workspace/gaia-tasks/{folder_name(task_id, title)}"


def show_row(task: TaskResponse, timezone: str) -> Shown:
    """Show a task as a line of a list."""
    zone = Timezone.parse_strict(timezone).tzinfo
    shown = _only_said({name: getattr(task, name) for name in _ROW}, zone)
    if task.priority.value != "none":
        shown["priority"] = task.priority.value
    if task.triggers:
        shown["starts"] = [_show_trigger(trigger, zone) for trigger in task.triggers]
    if task.apps:
        shown["apps"] = [
            {"id": app.integration_id, "connected": app.is_connected} for app in task.apps
        ]
    if task.progress.total:
        shown["steps_done"] = f"{task.progress.done} of {task.progress.total}"
    if task.latest_run is not None:
        shown["last_run"] = _only_said(
            {name: getattr(task.latest_run, name) for name in _RUN},
            zone,
        )
    if task.failure is not None:
        shown["did_not_work"] = _only_said(
            {name: getattr(task.failure, name) for name in _FAILURE}, zone
        )
    if task.assignee is TaskAssignee.GAIA:
        shown["folder"] = folder_of(task.id, task.title)
    return shown


def show_task(task: TaskDetailResponse, timezone: str) -> Shown:
    """Show a task with everything in it but GAIA's own notes, which are files.

    The user's own has none, unless GAIA did it once: its note is its details.
    """
    shown = show_row(task, timezone)
    if task.body:
        shown["details"] = task.body
    if task.checklist:
        shown["checklist"] = [item.model_dump(mode="json") for item in task.checklist]
    if task.subtasks:
        shown["subtasks"] = [show_row(subtask, timezone) for subtask in task.subtasks]
    if task.related:
        shown["builds_on"] = [link.model_dump(mode="json") for link in task.related]
    if task.ask is not None:
        shown["asking_the_user"] = " ".join(
            part for part in (task.ask.happened, task.ask.prompt) if part
        )
    if task.delivery is not None:
        shown["tells_the_user"] = task.delivery.value
    if task.notes or task.assignee is TaskAssignee.GAIA:
        shown["notes"] = [_file(note) for note in task.notes]
        shown["folder"] = folder_of(task.id, task.title)
    return shown


def show_match(match: TaskMatch) -> Shown:
    """Show a task a search found, with the words it was found by."""
    return {**match, "folder": folder_of(match["task_id"], match["title"])}


def _file(note: TaskNote) -> str:
    return f"{note.kind.value}.md"


def _show_trigger(trigger: TaskTriggerResponse, zone: tzinfo) -> Shown:
    shown = _only_said({name: getattr(trigger, name) for name in _TRIGGER}, zone)
    if trigger.every_weeks == 1:
        del shown["every_weeks"]
    if trigger.watch is not None:
        shown["watch"] = trigger.watch.sentence
    return shown


def _only_said(fields: Mapping[str, object], zone: tzinfo) -> Shown:
    """Leave out what is empty, and tell every moment by the user's clock, in words JSON holds."""
    return {
        name: value.astimezone(zone).isoformat(timespec="minutes")
        if isinstance(value, datetime)
        else value.isoformat()
        if isinstance(value, date | time)
        else value
        for name, value in fields.items()
        if value not in (None, [], False, "")
    }
