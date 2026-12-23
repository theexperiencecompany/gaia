"""What GAIA is told of the tasks it has open, and of the one it is working on or being asked about."""

from datetime import UTC, datetime, tzinfo

from app.constants.task_work import ACTIVE_TRACKED_SUMMARY_LIMIT
from app.constants.tasks import TaskDocumentKind, TaskNeed, TaskState
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.memory.user_time import resolve_user_timezone
from app.models.task_models import TaskDocument
from app.schemas.tasks import TaskResponse
from app.services.gaia_tasks_fs import file_name
from app.services.storage._vfs_common import folder_name
from app.services.tasks.reading import rows_of

_HEADING = (
    "YOUR OPEN TASKS (work you own; the user's own to-dos are not here, list_tasks has them):"
)
_NEEDS = {
    TaskNeed.APPROVAL: "waits for the user's approval",
    TaskNeed.CONNECT: "waits for the user to connect an app",
    TaskNeed.RECONNECT: "waits for the user to sign in to an app again",
    TaskNeed.BLIND: "can't see what it watches",
    TaskNeed.BROKEN_LINK: "waits for a task that was deleted",
}


@unit_of_work
async def open_tasks_block(user_id: str, bound_id: str | None) -> str:
    """List GAIA's open tasks, the one this run is about first; subtasks show as a count on their parent."""
    tasks = [
        task for task in await task_repository.open_of_gaia(user_id) if task.parent_id is None
    ][:ACTIVE_TRACKED_SUMMARY_LIMIT]
    bound = await task_repository.get(bound_id, user_id=user_id) if bound_id else None
    if bound is not None and bound.completed_at is None:
        tasks = [bound, *(task for task in tasks if task.id != bound.id)]
    if not tasks:
        return ""
    zone = (await resolve_user_timezone(user_id)).tzinfo
    lines = [_line(row, bound_id, zone) for row in await rows_of(user_id, tasks)]
    return "\n".join([_HEADING, *lines])


async def bound_task_banner(user_id: str, task_id: str) -> str:
    """Name the task this chat or run is about, and where its notes are."""
    task = await task_repository.get(task_id, user_id=user_id)
    if task is None:
        return ""
    has_observations = TaskDocumentKind.OBSERVATIONS in {
        note.kind for note in await task_repository.notes(task_id)
    }
    return _banner(task, has_observations=has_observations)


def _banner(task: TaskDocument, *, has_observations: bool) -> str:
    folder = f"/workspace/gaia-tasks/{folder_name(task.id, task.title)}"
    kinds = [TaskDocumentKind.CANVAS, TaskDocumentKind.ACTIVITY]
    if has_observations:
        kinds.append(TaskDocumentKind.OBSERVATIONS)
    files = ", ".join(f"{folder}/{file_name(kind)}" for kind in kinds)
    return (
        "THE TASK THIS IS ABOUT\n"
        f"   id: {task.id}\n"
        f"   title: {task.title}\n"
        f"   files: {files}\n"
        "\n"
        "   Write what you learn and do in this task's files, not elsewhere.\n"
        "   - Read canvas.md first. Its Standing rules are the user's instructions for this "
        "task: obey every one over your own defaults.\n"
        "   - Record progress and outcomes as a dated entry at the end "
        "of activity.md; keep Current State in canvas.md true; learnings go in canvas.md.\n"
        "   - Use `add_memory(...)` ONLY for durable facts that have nothing to do with this "
        "task (rare).\n"
        "   - To work on another task, name it by its id."
    )


def _line(task: TaskResponse, bound_id: str | None, zone: tzinfo) -> str:
    parts = [_stands(task, zone)]
    if task.due_on is not None:
        parts.append(f"due {task.due_on.isoformat()}")
    if task.progress.total:
        parts.append(f"{task.progress.done} of {task.progress.total} steps done")
    if task.flags:
        parts.append(", ".join(flag.value for flag in task.flags))
    this_one = "THIS ONE: " if task.id == bound_id else ""
    folder = f"/workspace/gaia-tasks/{folder_name(task.id, task.title)}/"
    return f'  {this_one}"{task.title}" | {" | ".join(parts)} | id: {task.id} | files: {folder}'


def _stands(task: TaskResponse, zone: tzinfo) -> str:
    """Say where a task stands and when it next starts, in one phrase."""
    if task.needs is TaskNeed.QUESTION:
        return "waits for the user's answer to your question"
    if task.needs is not None:
        return _NEEDS[task.needs]
    if task.state is TaskState.PAUSED:
        return "paused"
    if task.state is TaskState.RUNNING:
        return "running now"
    upcoming = [trigger.next_fire_at for trigger in task.triggers if trigger.next_fire_at]
    after = [at for at in upcoming if at > datetime.now(UTC)]
    when = f", next {min(after).astimezone(zone):%a %d %b %H:%M}" if after else ""
    if task.waiting_for is not None:
        return f"waits for {task.waiting_for}{when}"
    listens = sorted({t.trigger_name or t.kind.value for t in task.triggers if not t.next_fire_at})
    if listens:
        return f"starts on {', '.join(listens)}{when}"
    return f"{task.state.value}{when}"
