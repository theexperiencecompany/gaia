"""The last day of a listener or a task: what was waited for never came, or there is no more time."""

from datetime import datetime

from app.agents.prompts.task_prompts import LAST_DAY_NOTE, NEVER_CAME_NOTE, WATCH_OVER_NOTE
from app.constants.task_work import TaskCompleter
from app.constants.tasks import (
    TASK_START_BATCH,
    TaskAssignee,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
)
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import (
    TaskAnswer,
    TaskDocument,
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskUpdate,
)
from app.services.tasks.engine.closing import close
from app.services.tasks.engine.one_by_one import one_by_one
from app.services.tasks.listeners import let_go
from app.services.tasks.state import has_nothing_left
from app.services.tasks.watching.telling import tell_never
from app.utils.timezone import Timezone


async def end_expired(now: datetime) -> int:
    """End every listener and task whose last day has passed; return how many."""
    triggers = await task_trigger_repository.past_last_day(now, limit=TASK_START_BATCH)
    ended = await one_by_one(triggers, _stop_listening, now)
    tasks = await task_repository.past_last_day(now, limit=TASK_START_BATCH)
    return ended + await one_by_one(tasks, _wrap_up, now)


@unit_of_work
async def _stop_listening(seen: TaskTriggerDocument, now: datetime) -> bool:
    """End a listener, and see to its task when that was the last thing it had to go on."""
    task = await task_repository.lock(seen.task_id, user_id=seen.user_id)
    # pragma: no mutate start — a trigger names its own user
    trigger = await task_trigger_repository.get(seen.id, user_id=seen.user_id)
    # pragma: no mutate end
    if task is None or trigger is None or trigger.status is not TriggerStatus.ACTIVE:
        return False
    if trigger.expires_at is None or trigger.expires_at > now:
        return False
    ended = TaskTriggerUpdate(status=TriggerStatus.ENDED)
    if trigger.watch is not None:
        # A listener keeps its time: what it already heard is still to be read.
        ended = TaskTriggerUpdate(status=TriggerStatus.ENDED, next_fire_at=None)
    await task_trigger_repository.update(trigger.id, user_id=trigger.user_id, update=ended)
    await let_go([trigger])
    never_came = trigger.fire_count == 0 and trigger.last_event_at is None
    if never_came and trigger.watch is not None and trigger.set_by is TriggerSetter.USER:
        if task.is_live:
            await tell_never(task, trigger, trigger.watch, trigger.expires_at, now)
    elif never_came and trigger.kind is not TriggerKind.TASK and task.completed_at is None:
        note = NEVER_CAME_NOTE.format(
            event=_named(trigger),
            day=await _day(task, trigger.expires_at),
        )
        await task_event_repository.answer(
            task.user_id, task.id, f"never_came:{trigger.id}", TaskAnswer(note=note), now
        )
    else:
        await _leave_nothing_forgotten(task, trigger, now)
    return True


async def _leave_nothing_forgotten(
    task: TaskDocument, ended: TaskTriggerDocument, now: datetime
) -> None:
    """Finish a task whose last trigger has ended as the user asked, or have GAIA look at its own again."""
    triggers = (await task_trigger_repository.for_tasks(task.user_id, [task.id]))[task.id]
    if (
        not task.is_live
        or not has_nothing_left(triggers)
        # A run that is on, or about to be, settles it when it ends.
        or await task_run_repository.live(task.id) is not None
        or await task_event_repository.is_anything_waiting(task.id)
    ):
        return
    if ended.set_by is TriggerSetter.USER:
        await close(task, TaskCompleter.SYSTEM, now)
        return
    note = WATCH_OVER_NOTE.format(event=_named(ended))
    await task_event_repository.answer(
        task.user_id, task.id, f"watch_over:{ended.id}", TaskAnswer(note=note), now
    )


@unit_of_work
async def _wrap_up(seen: TaskDocument, now: datetime) -> bool:
    """Close a mail thread that went quiet; have GAIA finish anything else, once."""
    task = await task_repository.lock(seen.id, user_id=seen.user_id)
    if task is None or not task.is_live or task.expires_at is None or task.expires_at > now:
        return False
    if (
        task.external_ref_source is ExternalRefSource.GMAIL_THREAD
        or task.assignee is TaskAssignee.USER
    ):
        await close(task, TaskCompleter.SYSTEM, now)
        return True
    await task_repository.update(task.id, user_id=task.user_id, update=TaskUpdate(expires_at=None))
    note = LAST_DAY_NOTE.format(day=await _day(task, task.expires_at))
    await task_event_repository.answer(
        task.user_id,
        task.id,
        f"last_day:{task.expires_at.isoformat()}",
        TaskAnswer(note=note),
        now,
    )
    return True


def _named(trigger: TaskTriggerDocument) -> str:
    """Name what a listener waited for, as the user would."""
    if trigger.watch is not None:
        return f'"{trigger.watch.sentence}"'
    return trigger.trigger_name or "a request to its link"


async def _day(task: TaskDocument, at: datetime) -> str:
    """Name a day the way its user's calendar does."""
    user = await user_repository.get(task.user_id)
    return Timezone.parse_strict(user.timezone if user else None).format(at, "%A %d %B")
