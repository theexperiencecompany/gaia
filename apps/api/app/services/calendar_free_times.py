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
from app.services.calendar_events import Span, free_spans
from app.services.calendar_service import get_calendar_events
from app.services.integrations.user_integrations import get_connected_integration_ids
from app.utils.errors import IntegrationNotConnectedError
from shared.py.wide_events import log


async def has_calendar(user_id: str) -> bool:
    """Whether there is a calendar to work out the user's free times from."""
    return GOOGLE_CALENDAR_INTEGRATION_ID in await get_connected_integration_ids(user_id)


async def free_times(user_id: str, zone: tzinfo, now: datetime) -> list[Span] | None:
    """Return the user's free spans in the days ahead, on their clock; None when their calendar cannot say."""
    if not await has_calendar(user_id):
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
    return gaps(read.events, zone, now)


def gaps(events: Sequence[GoogleCalendarEventResource], zone: tzinfo, now: datetime) -> list[Span]:
    """Return what the events leave free of each day's hours, today from now on; weekends are left out."""
    here = now.astimezone(zone)
    free: list[Span] = []
    for ahead in range(FREE_TIME_DAYS + 1):
        day = here.date() + timedelta(days=ahead)
        if day.isoweekday() > 5:
            continue
        opens = datetime.combine(day, time(FREE_TIME_FROM_HOUR), tzinfo=zone)
        closes = datetime.combine(day, time(FREE_TIME_TO_HOUR), tzinfo=zone)
        free += free_spans(events, max(opens, here), closes, FREE_TIME_SHORTEST)
    return free
