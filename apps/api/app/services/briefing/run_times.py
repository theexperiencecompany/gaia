"""When the briefs land: each enabled brief's weekdays, at its hour past quiet hours.

The daily brief lands on its chosen weekdays at the user's hour, the weekly digest on Sunday
at WEEKLY_DIGEST_HOUR. A
brief whose hour falls inside quiet hours runs when they end, at the user's slot minute.
Every cron, description, next landing and the Inbox desk's sweep hour derive from that one spec.
"""

import calendar
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from app.constants.briefing import (
    DAILY_BRIEF_RUN_DAYS,
    DAILY_BRIEFING_WORKFLOW_KEY,
    EVERY_DAY,
    SUNDAY,
    WEEKLY_DIGEST_HOUR,
    WEEKLY_DIGEST_WORKFLOW_KEY,
)
from app.constants.todos import INBOX_DESK_LEAD_HOURS
from app.models.brief_settings_models import BriefingSchedule
from app.models.quiet_hours_models import QuietHours
from app.models.user_models import UserDocument
from app.services.briefing.formats import clock_time, weekday
from app.workers.brief_slots import slot_minute


@dataclass(frozen=True)
class BriefSlot:
    """One brief a schedule runs: the weekdays (Monday 0) it lands on, and its local time."""

    days: frozenset[int]
    at: time

    @property
    def cron(self) -> str:
        return f"{self.at.minute} {self.at.hour} * * {_cron_days(self.days)}"


def _cron_days(days: frozenset[int]) -> str:
    """Spell weekdays (Monday 0) as a cron day-of-week field (Sunday 0): "*", "1-5", "0"."""
    if days == EVERY_DAY:
        return "*"
    runs: list[list[int]] = []
    for number in sorted((day + 1) % 7 for day in days):
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return ",".join(f"{run[0]}-{run[-1]}" if len(run) > 1 else str(run[0]) for run in runs)


def _days_phrase(days: frozenset[int]) -> str:
    """Say which weekdays a brief lands on: "every day", "Monday to Friday", "on Sunday"."""
    if days == EVERY_DAY:
        return "every day"
    ordered = sorted(days)
    names = [calendar.day_name[day] for day in ordered]
    if len(ordered) > 2 and ordered == list(range(ordered[0], ordered[-1] + 1)):
        return f"{names[0]} to {names[-1]}"
    return f"on {', '.join(names)}"


def _past_quiet_hours(hour: int, quiet_hours: QuietHours) -> int:
    """Return hour, or the hour the quiet hours covering it end at."""
    # Quiet hours read only the hour on the clock; any day stands in for the brief's.
    slot = datetime.min.replace(hour=hour, tzinfo=UTC)  # pragma: no mutate — only .hour is read
    return quiet_hours.end_after(slot).hour


def _every_slot(
    schedule: BriefingSchedule, quiet_hours: QuietHours, minute: int
) -> dict[str, BriefSlot]:
    """Return both briefs' slots, by workflow key, whether or not the schedule runs them."""
    daily_hour = _past_quiet_hours(schedule.daily.hour, quiet_hours)
    weekly_hour = _past_quiet_hours(WEEKLY_DIGEST_HOUR, quiet_hours)
    return {
        DAILY_BRIEFING_WORKFLOW_KEY: BriefSlot(
            DAILY_BRIEF_RUN_DAYS[schedule.daily.days], time(daily_hour, minute)
        ),
        WEEKLY_DIGEST_WORKFLOW_KEY: BriefSlot(SUNDAY, time(weekly_hour, minute)),
    }


def brief_slots(
    schedule: BriefingSchedule, quiet_hours: QuietHours, minute: int
) -> dict[str, BriefSlot]:
    """Return the briefs the schedule runs, by workflow key, each at minute past its hour past quiet hours."""
    enabled = {
        DAILY_BRIEFING_WORKFLOW_KEY: schedule.daily.enabled,
        WEEKLY_DIGEST_WORKFLOW_KEY: schedule.weekly.enabled,
    }
    return {
        key: slot
        for key, slot in _every_slot(schedule, quiet_hours, minute).items()
        if enabled[key]
    }


def user_brief_slots(user: UserDocument, schedule: BriefingSchedule) -> dict[str, BriefSlot]:
    """Return the briefs the schedule runs for the user: past their quiet hours, at their slot minute."""
    return brief_slots(schedule, user.effective_quiet_hours, slot_minute(user.id))


_BRIEF_NAMES: dict[str, str] = {
    DAILY_BRIEFING_WORKFLOW_KEY: "a daily brief",
    WEEKLY_DIGEST_WORKFLOW_KEY: "the weekly digest",
}


def describe_briefing_schedule(slots: Mapping[str, BriefSlot]) -> str:
    """Say in plain words which briefs the slots run and when each lands."""
    runs = [
        f"{_BRIEF_NAMES[key]} {_days_phrase(slot.days)} at {clock_time(slot.at)}"
        for key, slot in slots.items()
    ]
    if not runs:
        return "no briefs at all"
    if DAILY_BRIEFING_WORKFLOW_KEY not in slots:
        [weekly] = runs
        return f"only {weekly}, no daily brief"
    return ", plus ".join(runs)


def _next_brief_slot(
    slots: Mapping[str, BriefSlot], now_local: datetime
) -> tuple[int, time] | None:
    """Return the soonest brief's days ahead (0 is today) and local time; None when briefs are off."""
    if not slots:
        return None
    return min(
        (days, slot.at)
        for slot in slots.values()
        for days in range(8)  # pragma: no mutate — day 7 repeats day 0's weekday, so 8+ never wins
        if (now_local + timedelta(days=days)).weekday() in slot.days
        and (days or now_local.time() < slot.at)
    )


def next_brief_lands(slots: Mapping[str, BriefSlot], now_local: datetime) -> str | None:
    """Say when the next brief of any kind lands on the user's clock ("tomorrow at 7:12 AM"); None when briefs are off."""
    ahead = _next_brief_slot(slots, now_local)
    if ahead is None:
        return None
    days, at = ahead
    day = {0: "today", 1: "tomorrow"}.get(days, weekday(now_local + timedelta(days=days)))
    return f"{day} at {clock_time(at)}"


def next_brief_at(slots: Mapping[str, BriefSlot], now_local: datetime) -> datetime | None:
    """Return the instant the next brief of any kind lands, in now_local's zone; None when briefs are off."""
    ahead = _next_brief_slot(slots, now_local)
    if ahead is None:
        return None
    days, at = ahead
    return datetime.combine((now_local + timedelta(days=days)).date(), at, tzinfo=now_local.tzinfo)


def briefing_cron(key: str, user: UserDocument, schedule: BriefingSchedule) -> str:
    """Return the cron the schedule gives the user's briefing workflow under key, at their slot minute.

    A workflow the schedule does not run keeps the cron it would run on.
    """
    return _every_slot(schedule, user.effective_quiet_hours, slot_minute(user.id))[key].cron


def inbox_desk_recurrence(schedule: BriefingSchedule, quiet_hours: QuietHours) -> str:
    """Return the Inbox desk's daily cron: INBOX_DESK_LEAD_HOURS before the daily brief."""
    hour = (_past_quiet_hours(schedule.daily.hour, quiet_hours) - INBOX_DESK_LEAD_HOURS) % 24
    return f"0 {hour} * * *"
