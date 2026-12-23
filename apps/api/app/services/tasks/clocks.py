"""When a trigger is next due."""

from collections.abc import Sequence
from datetime import datetime, timedelta
import zlib

from app.constants.task_work import CODE_SET_CHECK_SPREAD
from app.constants.tasks import TriggerStatus
from app.db.repositories.task_triggers import task_trigger_repository
from app.models.task_models import TaskTriggerDocument, TaskTriggerUpdate
from app.utils.cron_utils import get_next_run_time
from app.utils.timezone import Timezone


def next_time(cron: str, timezone: str | None, now: datetime) -> datetime:
    """Return the first time after now that cron names on timezone's clock."""
    return get_next_run_time(cron, now, Timezone.parse_strict(timezone))


async def follow_the_user(user_id: str, timezone: str, now: datetime) -> None:
    """Move every repeat on the user's own clock to where that clock now is."""
    for trigger in await task_trigger_repository.on_the_users_clock(user_id):
        if trigger.cron is not None:
            await task_trigger_repository.update(
                trigger.id,
                user_id=user_id,
                update=TaskTriggerUpdate(next_fire_at=next_time(trigger.cron, timezone, now)),
            )


async def restart_clocks(
    triggers: Sequence[TaskTriggerDocument], timezone: str, now: datetime
) -> None:
    """Put triggers back on the scheduler's list: a repeat at its next time, never the ones it missed."""
    for trigger in triggers:
        due = _due_again(trigger, timezone, now)
        if due is not None:
            await task_trigger_repository.update(
                trigger.id, user_id=trigger.user_id, update=TaskTriggerUpdate(next_fire_at=due)
            )


def _due_again(trigger: TaskTriggerDocument, timezone: str, now: datetime) -> datetime | None:
    if trigger.status is not TriggerStatus.ACTIVE:
        return None
    if trigger.cron is not None:
        return next_time(trigger.cron, trigger.timezone or timezone, now)
    if trigger.run_at is not None:
        return max(trigger.run_at, now)
    if trigger.watch is not None:
        deadline = trigger.watch.condition.reply_by
        return max(deadline, now) if deadline is not None else now
    return None


def spread_offset(task_id: str) -> timedelta:
    """Return a task's own share of an hour, so looks code plans for many at once do not start together."""
    return timedelta(
        seconds=zlib.crc32(task_id.encode()) % int(CODE_SET_CHECK_SPREAD.total_seconds())
    )
