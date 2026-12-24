"""Keep the briefs on the user's schedule: their time, and whether they are on.

When each brief lands is run_times'; this moves the tasks onto it. A change to the schedule,
quiet hours or timezone moves them. A schedule without a daily brief first moves every task
told in the brief off it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from app.constants.briefing import (
    BRIEFING_KIND_BY_TASK_KEY,
    DAILY_BRIEFING_TASK_KEY,
    BriefingKind,
)
from app.constants.error_codes import BRIEF_DELIVERY_TASKS_EXIST
from app.constants.tasks import TaskDelivery, TriggerKind
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.decorators.entitlements import is_paid
from app.models.brief_settings_models import (
    BriefDeliveryTask,
    BriefFreeDelivery,
    BriefingSchedule,
    BriefingScheduleState,
)
from app.models.briefing_state_models import BriefingStateUpdate
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument, TaskTriggerUpdate
from app.models.user_models import UserDocument
from app.schemas.tasks import ScheduleTriggerInput, TaskUpdateRequest
from app.services.analytics_service import capture
from app.services.briefing.clock import resolve_clock
from app.services.briefing.run_times import (
    BriefSlot,
    briefing_cron,
    inbox_desk_recurrence,
    user_brief_slots,
)
from app.services.tasks import writing
from app.services.tasks.clocks import next_time
from app.services.tasks.desk import follow_the_brief
from app.services.tasks.state import is_repeating
from app.services.user_service import require_user
from app.utils.errors import AppError
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.settings import (
    BriefingScheduleChangedVia,
    SettingsBriefingScheduleUpdated,
    SettingsBriefsOffBlocked,
    SettingsBriefsOffResolved,
)
from shared.py.wide_events import log


class BriefDeliveryTasksError(AppError):
    """Briefs cannot turn off while these tasks still deliver their results to the brief."""

    def __init__(self, tasks: Sequence[TaskDocument]) -> None:
        count = len(tasks)
        named = [BriefDeliveryTask(id=w.id, title=w.title) for w in tasks]
        super().__init__(
            message=(
                "1 task sends its results to your brief"
                if count == 1
                else f"{count} tasks send their results to your brief"
            ),
            why="With briefs off, their results would go nowhere",
            fix=f"Set {', '.join(w.title for w in named)} to Tell me now or Don't notify me, "
            "then turn briefs off",
            status_code=409,
            code=BRIEF_DELIVERY_TASKS_EXIST,
            public={"tasks": [w.model_dump() for w in named]},
        )


async def briefs_paused_for_plan(user_id: str, schedule: BriefingSchedule) -> bool:
    """Whether the user's schedule has briefs that do not run because they are not on Pro."""
    return schedule.any_enabled and not await is_paid(user_id)


async def briefing_schedule_state(user_id: str) -> BriefingScheduleState:
    """Return the user's schedule as it runs: paused while they are not on Pro, and the next daily."""
    user = await require_user(user_id)
    schedule = (await briefing_state_repository.state_for(user_id)).schedule
    paused = await briefs_paused_for_plan(user_id, schedule)
    daily = user_brief_slots(user, schedule).get(DAILY_BRIEFING_TASK_KEY)
    return BriefingScheduleState(
        **schedule.model_dump(),
        paused_for_plan=paused,
        next_daily_brief_at=None if paused else await _next_daily_brief_at(user_id, daily),
        has_daily_brief=daily is not None,
        daily_brief_lands_at=daily.at if daily is not None else None,
    )


async def _next_daily_brief_at(user_id: str, slot: BriefSlot | None) -> datetime | None:
    """Return when the daily brief next runs, or None when the schedule runs none."""
    if slot is None:
        return None
    return await task_trigger_repository.system_task_due(user_id, DAILY_BRIEFING_TASK_KEY)


async def _next_run_base(user: UserDocument, kind: BriefingKind) -> datetime:
    """Return where the moved schedule's next run is counted from.

    From tomorrow when today's brief already went out, so a same-day move never fires
    a second one; else from the start of today, so a slot moved earlier than now still
    fires today instead of being skipped (a past-due next run fires at once).
    """
    clock = resolve_clock(user.timezone)
    delivered = await briefing_repository.was_delivered(user.id, clock.today, kind)
    return clock.day_start(days_ago=-1 if delivered else 0)


async def _apply_enabled(task: TaskDocument, user: UserDocument, enabled: bool) -> None:
    """Switch a brief on when the schedule runs it and off when it drops it.

    On a free plan one the schedule runs waits for Pro, switched off for the lapsed plan, so
    upgrading switches it on; one it drops carries no reason, so nothing revives it.
    """
    if enabled and not await is_paid(user.id):
        await writing.switch_off_for(user.id, task.id, DeactivationReason.SUBSCRIPTION_LAPSED)
        return
    is_as_wanted = task.is_live if enabled else task.paused_at and task.pause_reason is None
    if is_as_wanted:
        return
    await writing.update_task(
        user.id, task.id, TaskUpdateRequest(is_paused=not enabled), _zone(user)
    )
    log.info("briefing.schedule_switched", user_id=user.id, task_id=task.id, on=enabled)


@unit_of_work
async def resync_briefing_schedules(user: UserDocument, *, has_moved: bool = False) -> None:
    """Fit the user's briefs to their stored schedule and quiet hours; has_moved when their clock did."""
    schedule = (await briefing_state_repository.state_for(user.id)).schedule
    enabled_keys = user_brief_slots(user, schedule)
    tasks = {
        task.system_key: task
        for task in await task_repository.system_tasks(user.id)
        if task.completed_at is None
    }
    for key, kind in BRIEFING_KIND_BY_TASK_KEY.items():
        task = tasks.get(key)
        if task is None:
            continue
        await _apply_enabled(task, user, key in enabled_keys)
        await _move(task, user, briefing_cron(key, user, schedule), kind, has_moved=has_moved)


@unit_of_work
async def _move(
    task: TaskDocument, user: UserDocument, cron: str, kind: BriefingKind, *, has_moved: bool
) -> None:
    """Give a brief its new time, counted so the day it moves on gets one brief, neither two nor none."""
    triggers = (await task_trigger_repository.for_tasks(user.id, [task.id])).get(task.id, [])
    trigger = next((t for t in triggers if t.kind is TriggerKind.SCHEDULE), None)
    if trigger is None:
        raise LookupError(f"Brief {task.id} has no time to move")
    if trigger.cron == cron and not has_moved:
        return
    if trigger.cron != cron:
        # pragma: no mutate start — the time it works out from the zone is counted again below
        await writing.replace_trigger(
            user.id, task.id, trigger.id, ScheduleTriggerInput(cron=cron), _zone(user)
        )
        # pragma: no mutate end
    # pragma: no mutate start — the trigger was read as this user's
    moved = await task_trigger_repository.get(trigger.id, user_id=user.id)
    # pragma: no mutate end
    if moved is not None and moved.next_fire_at is not None:
        due = next_time(cron, _zone(user), await _next_run_base(user, kind))
        await task_trigger_repository.update(
            trigger.id, user_id=user.id, update=TaskTriggerUpdate(next_fire_at=due)
        )
    log.info("briefing.schedule_moved", user_id=user.id, key=task.system_key, cron=cron)


def _zone(user: UserDocument) -> str:
    return Timezone.parse_strict(user.timezone).value


@dataclass(frozen=True)
class _BriefTaskMoves:
    """Where the tasks told in the brief go when the daily brief stops: chosen per id, the rest to rest."""

    chosen: Mapping[str, BriefFreeDelivery]
    rest: BriefFreeDelivery | None


async def _move_off_the_brief(
    user_id: str,
    schedule: BriefingSchedule,
    moves: _BriefTaskMoves,
    via: BriefingScheduleChangedVia,
) -> None:
    """Give every task told in the brief its new delivery; refuse, changing nothing, if one has none.

    With the weekly digest still on, one with no chosen delivery is told at once; with every
    brief off it has nowhere to go, so it is refused.
    """
    on_brief = await _repeating(user_id, await task_repository.told_in_brief(user_id))
    unchosen: BriefFreeDelivery | None = TaskDelivery.NOW if schedule.weekly.enabled else None
    fallback = moves.rest or unchosen
    deliveries = {task.id: moves.chosen.get(task.id, fallback) for task in on_brief}
    unresolved = [task for task in on_brief if deliveries[task.id] is None]
    if unresolved:
        capture(UserId(user_id), SettingsBriefsOffBlocked(workflow_count=len(unresolved), via=via))
        raise BriefDeliveryTasksError(unresolved)
    for task in on_brief:
        told_elsewhere = TaskUpdateRequest(delivery=deliveries[task.id])
        # pragma: no mutate start — it names no time to read in a zone
        await writing.update_task(user_id, task.id, told_elsewhere, Timezone.utc().value)
        # pragma: no mutate end
    if on_brief and not schedule.any_enabled:
        moved_to = list(deliveries.values())
        capture(
            UserId(user_id),
            SettingsBriefsOffResolved(
                moved_to_now=moved_to.count(TaskDelivery.NOW),
                moved_to_silent=moved_to.count(TaskDelivery.SILENT),
                via=via,
            ),
        )


async def _repeating(user_id: str, tasks: Sequence[TaskDocument]) -> list[TaskDocument]:
    """Keep the tasks that go on: a one-off with no brief to wait for is simply told now."""
    triggers = await task_trigger_repository.for_tasks(user_id, [task.id for task in tasks])
    return [task for task in tasks if is_repeating(triggers.get(task.id, []))]


@unit_of_work
async def _store_schedule(
    user_id: str,
    schedule: BriefingSchedule,
    moves: _BriefTaskMoves,
    via: BriefingScheduleChangedVia,
) -> None:
    """Store a schedule with everything that follows it: the tasks it told, the briefs, the Inbox desk."""
    user = await require_user(user_id)
    before = (await briefing_state_repository.state_for(user_id)).schedule
    if not schedule.daily.enabled:
        await _move_off_the_brief(user_id, schedule, moves, via)
    await briefing_state_repository.upsert(user_id, BriefingStateUpdate(schedule=schedule))
    await resync_briefing_schedules(user)
    quiet_hours = user.effective_quiet_hours
    await follow_the_brief(
        user_id,
        inbox_desk_recurrence(before, quiet_hours),
        inbox_desk_recurrence(schedule, quiet_hours),
    )


async def set_briefing_schedule(
    user_id: str,
    schedule: BriefingSchedule,
    via: BriefingScheduleChangedVia,
    *,
    task_deliveries: Mapping[str, BriefFreeDelivery] | None = None,
    brief_tasks_to: BriefFreeDelivery | None = None,
) -> BriefingSchedule:
    """Store the user's briefing schedule and move the briefs onto it.

    A schedule with no daily brief first moves each task told in the brief off it:
    to its delivery in task_deliveries, else brief_tasks_to, else (weekly still on)
    Tell me now, raising BriefDeliveryTasksError while any has none.
    """
    moves = _BriefTaskMoves(chosen=task_deliveries or {}, rest=brief_tasks_to)
    await _store_schedule(user_id, schedule, moves, via)
    daily, weekly = schedule.daily, schedule.weekly
    log.audit(
        "briefing schedule updated",
        actor=user_id,
        daily_enabled=daily.enabled,
        daily_days=daily.days,
        hour=daily.hour,
        weekly_enabled=weekly.enabled,
        via=via,
    )
    capture(
        UserId(user_id),
        SettingsBriefingScheduleUpdated(
            daily_enabled=daily.enabled,
            daily_days=daily.days.value,
            hour=daily.hour,
            daily_channels=sorted(c.value for c in daily.channels),
            weekly_enabled=weekly.enabled,
            weekly_channels=sorted(c.value for c in weekly.channels),
            via=via,
        ),
    )
    return schedule
