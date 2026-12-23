"""The one look GAIA plans at a task of its own, for when nothing else wakes it."""

from datetime import datetime

from app.constants.tasks import TriggerKind, TriggerSetter, TriggerStatus
from app.db.repositories.task_triggers import task_trigger_repository
from app.models.task_models import TaskDocument, TaskTriggerDocument, TaskTriggerUpdate
from shared.py.ids import new_object_id


def gaias_check(triggers: list[TaskTriggerDocument]) -> TaskTriggerDocument | None:
    """Return the check GAIA planned before, whose row the next one takes over."""
    return next(
        (t for t in triggers if t.kind is TriggerKind.AT and t.set_by is TriggerSetter.GAIA), None
    )


async def look_at(task: TaskDocument, at: datetime, triggers: list[TaskTriggerDocument]) -> None:
    """Have GAIA look at a task again at one time, in place of the look it had planned."""
    earlier = gaias_check(triggers)
    if earlier is not None:
        await task_trigger_repository.update(
            earlier.id,
            user_id=task.user_id,
            update=TaskTriggerUpdate(run_at=at, next_fire_at=at, status=TriggerStatus.ACTIVE),
        )
        return
    await task_trigger_repository.create(
        TaskTriggerDocument(
            id=new_object_id(),
            user_id=task.user_id,
            task_id=task.id,
            kind=TriggerKind.AT,
            set_by=TriggerSetter.GAIA,
            run_at=at,
            next_fire_at=at,
        )
    )


async def stop_looking(task: TaskDocument, triggers: list[TaskTriggerDocument]) -> None:
    """Drop the look GAIA had planned at a task that something else will wake."""
    planned = gaias_check(triggers)
    if planned is not None and planned.status is not TriggerStatus.ENDED:
        await task_trigger_repository.update(
            planned.id,
            user_id=task.user_id,
            update=TaskTriggerUpdate(status=TriggerStatus.ENDED, next_fire_at=None),
        )
