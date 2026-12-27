"""Finishing a task, whoever or whatever finished it: everything that hangs on it hears of it here."""

from datetime import datetime

from app.constants.task_work import SUBTASK_PARENT_WAKE_DELAY, TaskCompleter, WaitingOn
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import TaskDocument, TaskUpdate
from app.services.tasks.engine.arriving import tell_followers
from app.services.tasks.engine.asking import stop_asking
from app.services.tasks.engine.next_look import gaias_check, look_at
from app.services.tasks.engine.pausing import stop
from app.services.tasks.engine.stopping import stop_work_once_saved
from app.services.tasks.keeping_up import count
from shared.py.analytics.catalog.tasks import TaskFinished
from shared.py.ids import new_object_id


@unit_of_work
async def close(task: TaskDocument, by: TaskCompleter, now: datetime) -> None:
    """Mark a task done with its open subtasks, and start what waited for it.

    One finished from inside its own run lets that run end first: its followers read what it did.
    """
    await task_repository.update(
        task.id,
        user_id=task.user_id,
        update=TaskUpdate(completed_at=now, completed_by=by, waiting_on=None, waiting_for=None),
    )
    await stop(task, is_over=True)
    await stop_asking(task, now.isoformat())
    if by is TaskCompleter.USER:
        stop_work_once_saved(task.user_id, task.id)
    count(task.user_id, TaskFinished(assignee=task.assignee.value, by=by.value))
    for subtask in await task_repository.list_children(task.user_id, task.id):
        if subtask.completed_at is None:
            await close(subtask, by, now)
    run = await task_run_repository.live(task.id)
    if run is None or by is not TaskCompleter.GAIA:
        # The run's own end says it again under the same key, which counts once.
        await tell_followers(task.user_id, task.id, new_object_id() if run is None else run.id, now)
    if task.parent_id is not None:
        await _wake_parent(task.user_id, task.parent_id, now)


@unit_of_work
async def close_if_open(seen: TaskDocument, by: TaskCompleter, now: datetime) -> bool:
    """Finish a task read earlier; False when it was finished or deleted since."""
    task = await task_repository.lock(seen.id, user_id=seen.user_id)
    if task is None or task.completed_at is not None:
        return False
    await close(task, by, now)
    return True


async def _wake_parent(user_id: str, parent_id: str, now: datetime) -> None:
    """Have a parent that waits on its subtasks look at what this one did, soon."""
    parent = await task_repository.lock(parent_id, user_id=user_id)
    if parent is None or not parent.is_live or parent.waiting_on is not WaitingOn.SUBTASKS:
        return
    soon = now + SUBTASK_PARENT_WAKE_DELAY
    triggers = (await task_trigger_repository.for_tasks(user_id, [parent_id])).get(parent_id, [])
    planned = gaias_check(triggers)
    if planned is not None and planned.next_fire_at is not None:
        soon = min(soon, planned.next_fire_at)
    await look_at(parent, soon, triggers)
