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
from app.constants.todos import NEEDS_REPLY_LABEL
from app.db.repositories.reminders import reminder_repository
from app.db.repositories.todos import todo_repository
from app.decorators.caching import Cacheable
from app.models.calendar_models import GoogleCalendarEventResource
from app.models.moment_models import (
    AllClearMoment,
    EventMoment,
    MailMoment,
    Moment,
    ReminderMoment,
)
from app.models.reminder_models import ReminderDocument
from app.models.todo_models import TodoDocument
from app.services.briefing.calendar_read import CalendarGap, fetch_calendar
from app.services.briefing.clock import UserClock, resolve_clock


async def current_moment(user_id: str, user_timezone: str | None) -> Moment | None:
    """Return what is going on for the user right now, or None when nothing is known."""
    clock = resolve_clock(user_timezone)
    now = datetime.now(UTC)
    ahead, reminders, mail = await asyncio.gather(
        _meetings_ahead(user_id),
        reminder_repository.find_scheduled_between(user_id, now, clock.day_start(days_ago=-1)),
        todo_repository.list_active_tracked(
            user_id, limit=MOST_MAIL_COUNTED, labels=[NEEDS_REPLY_LABEL]
        ),
    )
    return (
        _meeting_now(ahead.meetings, now)
        or _reminder_now(reminders, now)
        or _mail_waiting(mail)
        or await _all_clear(user_id, clock, has_more_today=bool(ahead.meetings or reminders))
    )


class _MeetingsAhead(BaseModel):
    """The meetings on now or starting before the calendar is asked again."""

    meetings: list[EventMoment] = Field(default_factory=list)
    #: The calendar was not there to read, so it is asked again next time.
    degraded: bool = False


@Cacheable(key_pattern=CALENDAR_CACHE_KEY, ttl=CALENDAR_CACHE_TTL, model=_MeetingsAhead)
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


def _reminder_now(reminders: list[ReminderDocument], now: datetime) -> ReminderMoment | None:
    first = next(iter(reminders), None)
    if first is None or first.scheduled_at is None or first.scheduled_at > now + REMINDER_SOON:
        return None
    return ReminderMoment(title=first.payload.title, due_at=first.scheduled_at)


def _mail_waiting(threads: list[TodoDocument]) -> MailMoment | None:
    if not threads:
        return None
    sender, separator, _about = threads[0].title.partition(MAIL_TITLE_SEPARATOR)
    return MailMoment(count=len(threads), sender=sender if separator else None)


async def _all_clear(
    user_id: str, clock: UserClock, *, has_more_today: bool
) -> AllClearMoment | None:
    if has_more_today:
        return None
    completed, next_due = await asyncio.gather(
        todo_repository.list_completed_since(user_id, since=clock.day_start()),
        todo_repository.next_due(user_id, after=datetime.min.replace(tzinfo=UTC)),
    )
    is_day_done = next_due is None or (
        next_due.due_date is not None and next_due.due_date >= clock.day_start(days_ago=-1)
    )
    return AllClearMoment() if completed and is_day_done else None
