"""Completing a tracked todo and queueing its runs.

Below both todo_service and tracked_todo_service, which each need them.
"""

from datetime import UTC, datetime

from app.constants.todos import (
    EXECUTE_TRACKED_TODO_TASK,
    SUB_TODO_PARENT_WAKE_DELAY,
    TodoActivityEvent,
    TodoCompleter,
    WaitingOn,
)
from app.db.repositories.todos import todo_repository
from app.models.todo_models import TodoDocument, TodoUpdate
from app.services.gaia_tasks_fs import schedule_gaia_tasks_sync
from app.services.todo_activity import record_todo_activity
from app.services.todo_canvas_storage import build_vfs_label
from app.services.triggers.subscription_service import teardown_subscriptions
from app.utils.occurrence import occurrence_stamp
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log


async def complete_tracked_todo(
    todo_id: str,
    user_id: str,
    summary: str | None,
    *,
    by: TodoCompleter,
    reason: str | None = None,
    parent_id: str | None = None,
) -> bool:
    """Complete a tracked todo and its open sub-todos, as by: log it, mark it done, stop its watches."""
    doc = await todo_repository.get(todo_id, user_id=user_id)
    if not doc:
        return False

    # Guard against double-completion
    if doc.completed:
        return True

    # Sub-todos first, so a retry after a partial failure finds the parent still open.
    await _complete_open_sub_todos(doc, by)

    now = datetime.now(UTC)

    await record_todo_activity(
        todo_id,
        user_id,
        TodoActivityEvent.COMPLETED,
        {"by": by.value}
        | ({"summary": summary} if summary else {})
        | ({"reason": reason} if reason else {})
        | ({"with_parent": parent_id} if parent_id else {}),
    )

    # Derived, never the stored one: legacy docs carry a host-side /users/<uid>/todos/<id>
    # label this heals. The repository's cache refresh shows the completion at once.
    await todo_repository.update(
        todo_id,
        user_id=user_id,
        update=TodoUpdate(
            completed=True,
            completed_at=now,
            completed_by=by,
            vfs_path=build_vfs_label(todo_id),
        ),
    )

    # A completed todo must stop watching. Teardown lives here rather than at
    # the callers (tool, sweep, worker) so no completion path can forget it.
    await teardown_subscriptions(todo_id, user_id, reason="completed")

    # Again, for any sub-todo created after the first sweep and before the parent closed.
    await _complete_open_sub_todos(doc, by)
    # A sub-todo reports to its parent: its outcome is in the parent's next run.
    if doc.parent_todo_id:
        await record_todo_activity(
            doc.parent_todo_id,
            user_id,
            TodoActivityEvent.SUB_TODO_COMPLETED,
            {"todo": todo_id, "title": doc.title} | ({"summary": summary} if summary else {}),
        )
        await _wake_waiting_parent(doc.parent_todo_id, user_id)

    log.info("tracked_todo.completed", todo_id=todo_id, user_id=user_id, summary=summary)
    schedule_gaia_tasks_sync(user_id)
    return True


async def _wake_waiting_parent(parent_id: str, user_id: str) -> None:
    """Run a parent that waits on its sub-todos soon after one of them completes."""
    parent = await todo_repository.get(parent_id, user_id=user_id)
    if parent is None or parent.completed or parent.waiting_on is not WaitingOn.SUB_TODOS:
        return
    wake_at = datetime.now(UTC) + SUB_TODO_PARENT_WAKE_DELAY
    if parent.scheduled_at is not None and parent.scheduled_at <= wake_at:
        return
    await todo_repository.update(
        parent_id, user_id=user_id, update=TodoUpdate(scheduled_at=wake_at)
    )
    await schedule_execution(parent_id, wake_at)


async def _complete_open_sub_todos(parent: TodoDocument, by: TodoCompleter) -> None:
    for child in await todo_repository.find_sub_todos(parent.user_id, [parent.id]):
        if not child.completed:
            await complete_tracked_todo(
                child.id,
                parent.user_id,
                summary=None,
                by=by,
                parent_id=parent.id,
            )


async def schedule_execution(
    todo_id: str,
    scheduled_at: datetime,
    *,
    defer_until: datetime | None = None,
) -> bool:
    """Queue the run armed for scheduled_at; False when that occurrence is already queued.

    Store scheduled_at on the todo first: the job id dedupes a repeat enqueue,
    and a fire whose todo has moved off its stamp is dropped as stale, which is
    how a reschedule retires the job ARQ cannot cancel. defer_until only delays it.
    """
    # A naive datetime is read as UTC, so the stamp must name that instant.
    armed_for = scheduled_at if scheduled_at.tzinfo else scheduled_at.replace(tzinfo=UTC)
    stamp = occurrence_stamp(armed_for)
    pool = await RedisPoolManager.get_pool()
    job = await enqueue_worker_job(
        pool,
        EXECUTE_TRACKED_TODO_TASK,
        todo_id,
        scheduled_for=stamp,
        _job_id=f"{EXECUTE_TRACKED_TODO_TASK}:{todo_id}:{stamp}",
        _defer_until=defer_until or armed_for,
    )
    return job is not None
