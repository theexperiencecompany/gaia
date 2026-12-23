"""Reminders coming due: each rings once for its time, and once more if it is ignored.

Marking a reminder as rung and owing its message are one transaction, so it neither rings twice
nor is forgotten. The message itself is telling.py's, run from the outbox.
"""

from datetime import datetime

from app.constants.tasks import REMINDER_FOLLOW_UP_AFTER, TASK_START_BATCH
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import Owed, TaskReminder
from app.models.task_models import TaskDocument, TaskUpdate
from app.services.scheduler_metrics import ScheduledTaskKind, observe_lateness
from app.services.tasks.engine.one_by_one import one_by_one


async def ring_due(now: datetime) -> int:
    """Ring what came due and follow up on what was ignored; return how many."""
    due = await task_repository.due_to_ring(now, limit=TASK_START_BATCH)
    rung = await one_by_one(due, _ring_if_still_due, now)
    ignored = await task_repository.ignored_since(
        now - REMINDER_FOLLOW_UP_AFTER, limit=TASK_START_BATCH
    )
    return rung + await one_by_one(ignored, _follow_up_if_still_ignored, now)


@unit_of_work
async def _ring_if_still_due(seen: TaskDocument, now: datetime) -> bool:
    task = await task_repository.lock(seen.id, user_id=seen.user_id)
    if task is None or not task.is_live or task.reminded_at is not None:
        return False
    if task.due_at is None or task.due_at > now:
        return False
    await ring(task, task.due_at, now)
    return True


@unit_of_work
async def ring(task: TaskDocument, due_at: datetime, now: datetime) -> None:
    """Mark a locked task as rung now and owe its message."""
    observe_lateness(ScheduledTaskKind.REMINDER, due_at, now)
    await task_repository.update(
        task.id, user_id=task.user_id, update=TaskUpdate(reminded_at=now, reminder_count=1)
    )
    await _owe(task, now, is_follow_up=False)


@unit_of_work
async def _follow_up_if_still_ignored(seen: TaskDocument, now: datetime) -> bool:
    task = await task_repository.lock(seen.id, user_id=seen.user_id)
    if task is None or not task.is_live or task.reminder_count != 1 or task.reminded_at is None:
        return False
    if task.reminded_at != seen.reminded_at:
        return False
    await task_repository.update(task.id, user_id=task.user_id, update=TaskUpdate(reminder_count=2))
    if task.done_until is not None and task.done_until > now:
        return False
    await _owe(task, task.reminded_at, is_follow_up=True)
    return True


async def _owe(task: TaskDocument, rang_at: datetime, *, is_follow_up: bool) -> None:
    kind = "follow_up" if is_follow_up else "ring"
    await outbox_repository.add(
        [
            Owed(
                payload=TaskReminder(
                    user_id=task.user_id,
                    task_id=task.id,
                    rang_at=rang_at,
                    is_follow_up=is_follow_up,
                ),
                key=f"{task.id}:{rang_at.isoformat()}:{kind}",
            )
        ],
        user_id=task.user_id,
    )
