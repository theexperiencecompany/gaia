"""Decides the one thing a new chat opens on, from what GAIA really knows about the user's day.

The first that holds wins: a meeting on or about to start, a reminder about to go off, mail
waiting on an answer, a day that is done. Nothing holding is None, and the app says hello.
"""

import asyncio
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.constants.moment import (
    CALENDAR_CACHE_KEY,
    CALENDAR_CACHE_TTL,
    CALENDAR_REACH,
    EVENT_SOON,
    LONGEST_MEETING,
    MAIL_TITLE_SEPARATOR,
    MOST_MAIL_COUNTED,
    REMINDER_SOON,
)
from app.constants.tasks import TaskFlag
from app.db.repositories.tasks import task_repository
from app.decorators.caching import Cacheable
from app.models.calendar_models import GoogleCalendarEventResource
from app.models.moment_models import (
    AllClearMoment,
    EventMoment,
    MailMoment,
    Moment,
    ReminderMoment,
)
from app.models.task_models import TaskDocument
from app.services.briefing.calendar_read import CalendarGap, fetch_calendar
from app.services.briefing.clock import UserClock, resolve_clock


async def current_moment(user_id: str, user_timezone: str | None) -> Moment | None:
    """Return what is going on for the user right now, or None when nothing is known."""
    clock = resolve_clock(user_timezone)
    now = datetime.now(UTC)
    ahead, open_tasks = await asyncio.gather(
        _meetings_ahead(user_id), task_repository.list_open(user_id)
    )
    due_today = sorted(
        (due, task.title, task.is_reminder)
        for task in open_tasks
        if (due := task.due_at) is not None and due < clock.day_start(days_ago=-1)
    )
    reminders = [
        ReminderMoment(title=title, due_at=due)
        for due, title, is_reminder in due_today
        if is_reminder and due >= now
    ]
    return (
        _meeting_now(ahead.meetings, now)
        or _reminder_now(reminders, now)
        or _mail_waiting([task for task in open_tasks if TaskFlag.NEEDS_REPLY in task.flags])
        or await _all_clear(user_id, clock, has_more_today=bool(ahead.meetings or due_today))
    )


class _MeetingsAhead(BaseModel):
    """The meetings on now or starting before the calendar is asked again."""

    meetings: list[EventMoment] = Field(default_factory=list)
    #: The calendar was not there to read, so it is asked again next time.
    degraded: bool = False


@Cacheable(key_pattern=CALENDAR_CACHE_KEY, ttl=CALENDAR_CACHE_TTL)
async def _meetings_ahead(user_id: str) -> _MeetingsAhead:
    now = datetime.now(UTC)
    events = await fetch_calendar(user_id, now, now + CALENDAR_REACH)
    if isinstance(events, CalendarGap):
        return _MeetingsAhead(degraded=True)
    return _MeetingsAhead(
        meetings=[meeting for event in events if (meeting := _as_meeting(event)) is not None]
    )


def _as_meeting(event: GoogleCalendarEventResource) -> EventMoment | None:
    title = (event.summary or "").strip()
    starts = event.start.dateTime if event.start is not None else None
    ends = event.end.dateTime if event.end is not None else None
    if not (title and starts and ends):
        return None
    meeting = EventMoment(
        title=title, starts_at=datetime.fromisoformat(starts), ends_at=datetime.fromisoformat(ends)
    )
    return meeting if meeting.ends_at - meeting.starts_at <= LONGEST_MEETING else None


def _meeting_now(meetings: list[EventMoment], now: datetime) -> EventMoment | None:
    """Return the next meeting when it starts soon, else the one that is on."""
    near = [m for m in meetings if m.starts_at - EVENT_SOON <= now < m.ends_at]
    return max(near, key=lambda m: m.starts_at, default=None)


def _reminder_now(reminders: list[ReminderMoment], now: datetime) -> ReminderMoment | None:
    first = next(iter(reminders), None)
    return first if first is not None and first.due_at <= now + REMINDER_SOON else None


def _mail_waiting(threads: list[TaskDocument]) -> MailMoment | None:
    if not threads:
        return None
    sender, separator, _about = threads[0].title.partition(MAIL_TITLE_SEPARATOR)
    count = min(len(threads), MOST_MAIL_COUNTED)
    return MailMoment(count=count, sender=sender if separator else None)


async def _all_clear(
    user_id: str, clock: UserClock, *, has_more_today: bool
) -> AllClearMoment | None:
    """Return the done day once something was finished in it and nothing in it is left."""
    if has_more_today:
        return None
    is_anything_done = await task_repository.list_done(user_id, limit=1, since=clock.day_start())
    return AllClearMoment() if is_anything_done else None
