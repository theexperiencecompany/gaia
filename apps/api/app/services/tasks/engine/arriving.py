"""Events reaching a task: each is stored once, then a burst of them starts one run together."""

from dataclasses import dataclass
from datetime import datetime

from app.constants.tasks import EVENT_QUIET, EVENT_QUIET_CAP, TaskAssignee, TriggerStatus
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import TaskEventDocument, TaskTriggerDocument, TaskTriggerUpdate
from shared.py.ids import new_object_id


@dataclass(frozen=True, slots=True)
class Pace:
    """How soon an event's run may start, when it is not the usual quiet minute."""

    is_urgent: bool = False
    #: Why it may break quiet hours; such an event is urgent too.
    interrupts_because: str | None = None
    #: The end of the quiet hours that hold it back.
    not_before: datetime | None = None


@unit_of_work
async def receive(
    trigger: TaskTriggerDocument,
    event_key: str,
    payload: dict[str, object],
    now: datetime,
    pace: Pace = Pace(),
) -> bool:
    """Keep an event for its task's next run; False when it came before or nothing wants it.

    The run waits for a quiet minute, or fifteen on a source that never pauses, unless pace says
    otherwise. A task GAIA had to switch off keeps its events for when it is back on; one the user
    switched off hears nothing.
    """
    task = await task_repository.lock(trigger.task_id, user_id=trigger.user_id)
    # pragma: no mutate start — a trigger names its own user
    stored = await task_trigger_repository.get(trigger.id, user_id=trigger.user_id)
    # pragma: no mutate end
    if task is None or task.completed_at is not None or task.assignee is not TaskAssignee.GAIA:
        return False
    if task.paused_at is not None and task.pause_reason is None:
        return False
    if stored is None or stored.status is TriggerStatus.ENDED:
        return False
    if stored.expires_at is not None and stored.expires_at <= now:
        return False
    if stored.max_fires is not None and stored.fire_count >= stored.max_fires:
        return False
    is_new = await task_event_repository.receive(
        TaskEventDocument(
            id=new_object_id(),
            user_id=trigger.user_id,
            trigger_id=trigger.id,
            task_id=trigger.task_id,
            event_key=event_key,
            payload=payload,
            received_at=now,
            interrupts_because=pace.interrupts_because,
        )
    )
    if not is_new:
        return False
    is_startable = task.is_live and stored.status is TriggerStatus.ACTIVE
    is_already_due = stored.next_fire_at is not None and stored.next_fire_at <= now
    await task_trigger_repository.update(
        trigger.id,
        user_id=trigger.user_id,
        update=TaskTriggerUpdate(
            last_event_at=now,
            next_fire_at=(
                await _starts_at(
                    task.id,
                    now,
                    is_urgent=pace.is_urgent
                    or is_already_due
                    or pace.interrupts_because is not None,
                    not_before=pace.not_before,
                )
                if is_startable
                else None
            ),
        ),
    )
    return True


async def _starts_at(
    task_id: str, now: datetime, *, is_urgent: bool, not_before: datetime | None
) -> datetime:
    if is_urgent:
        return now
    first = await task_event_repository.first_waiting(task_id) or now
    settled = min(now + EVENT_QUIET, first + EVENT_QUIET_CAP)
    return max(settled, now, not_before or now)


async def tell_followers(user_id: str, task_id: str, finish_key: str, now: datetime) -> None:
    """Start the tasks that wait for this one to finish; finish_key names this finish, so it counts once."""
    for follower in await task_trigger_repository.followers(user_id, task_id):
        await receive(follower, finish_key, {"task_id": task_id}, now, Pace(is_urgent=True))
