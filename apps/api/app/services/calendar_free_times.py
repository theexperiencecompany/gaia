"""When the user is free in the days ahead, worked out by code, so a reply never offers a time that is taken."""

from collections.abc import Sequence
from datetime import datetime, time, timedelta, tzinfo

from fastapi import HTTPException

from app.constants.integrations import GOOGLE_CALENDAR_INTEGRATION_ID
from app.constants.mail_threads import (
    FREE_TIME_DAYS,
    FREE_TIME_FROM_HOUR,
    FREE_TIME_SHORTEST,
    FREE_TIME_TO_HOUR,
)
from app.models.calendar_models import GoogleCalendarEventResource
from app.services.calendar_service import get_calendar_events
from app.services.integrations.user_integrations import get_connected_integration_ids
from app.utils.errors import IntegrationNotConnectedError
from shared.py.wide_events import log

Span = tuple[datetime, datetime]


async def free_times(user_id: str, zone: tzinfo, now: datetime) -> list[Span] | None:
    """Return the user's free spans in the days ahead, on their clock; None when their calendar cannot say."""
    if GOOGLE_CALENDAR_INTEGRATION_ID not in await get_connected_integration_ids(user_id):
        return None
    until = now + timedelta(days=FREE_TIME_DAYS + 1)
    try:
        read = await get_calendar_events(
            user_id, time_min=now.isoformat(), time_max=until.isoformat(), fetch_all=True
        )
    except (IntegrationNotConnectedError, HTTPException):
        log.warning("free_times.calendar_unavailable")
        return None
    if read.calendars_failed:
        # One calendar unread may hold the very meeting a free time would clash with.
        log.warning("free_times.calendar_unavailable", calendars_failed=len(read.calendars_failed))
        return None
    return gaps([event for event in read.events if not event.declined_by_user], zone, now)


def gaps(events: Sequence[GoogleCalendarEventResource], zone: tzinfo, now: datetime) -> list[Span]:
    """Return what the events leave free of each day's hours, today from now on; weekends are left out."""
    busy = sorted(span for event in events if (span := _busy(event, zone)) is not None)
    here = now.astimezone(zone)
    free: list[Span] = []
    for ahead in range(FREE_TIME_DAYS + 1):
        day = here.date() + timedelta(days=ahead)
        if day.isoweekday() > 5:
            continue
        opens = datetime.combine(day, time(FREE_TIME_FROM_HOUR), tzinfo=zone)
        at, closes = max(opens, here), datetime.combine(day, time(FREE_TIME_TO_HOUR), tzinfo=zone)
        for starts, ends in busy:
            if starts >= closes or ends <= at:
                continue
            _keep(free, at, starts)
            at = max(at, ends)
        _keep(free, at, closes)
    return free


def _keep(free: list[Span], starts: datetime, ends: datetime) -> None:
    if ends - starts >= FREE_TIME_SHORTEST:
        free.append((starts, ends))


def _busy(event: GoogleCalendarEventResource, zone: tzinfo) -> Span | None:
    """Return the time an event takes; an all-day one is a note on the day, not a meeting."""
    if event.start is None or event.end is None:
        return None
    if not event.start.dateTime or not event.end.dateTime:
        return None
    return (
        datetime.fromisoformat(event.start.dateTime).astimezone(zone),
        datetime.fromisoformat(event.end.dateTime).astimezone(zone),
    )
