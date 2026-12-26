"""What GAIA makes of one Google Calendar event: how the agent reads it, and how a change is written."""

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta, tzinfo
from textwrap import shorten
from typing import cast

from app.constants.calendar import DEFAULT_EVENT_DURATION, EVENT_NOTES_MAX_CHARS
from app.models.calendar_models import (
    CalendarEventRead,
    CalendarResponse,
    FreeTime,
    GoogleCalendarEventDateTime,
    GoogleCalendarEventResource,
    GoogleCalendarPerson,
)

Span = tuple[datetime, datetime]


def _guest_line(guest: GoogleCalendarPerson) -> str:
    """Return a guest as "Name <email>: answer"."""
    who = guest.displayName or guest.email or "a guest"
    if guest.displayName and guest.email:
        who = f"{guest.displayName} <{guest.email}>"
    return f"{who}: {guest.answer}" if guest.answer else who


def read_event(event: GoogleCalendarEventResource, names: dict[str, str]) -> CalendarEventRead:
    """Return an event as the agent reads it; names maps a calendar's id to what it is called."""
    start = event.start or GoogleCalendarEventDateTime()
    end = event.end or GoogleCalendarEventDateTime()
    calendar_id = event.calendarId or ""
    read: CalendarEventRead = {
        "id": event.id or "",
        "calendar_id": calendar_id,
        "calendar_name": names.get(calendar_id, event.calendarTitle or ""),
        "summary": event.summary or "No Title",
        "start_time": start.dateTime or start.date or "",
        "end_time": end.dateTime or end.date or "",
    }
    may_say = {
        "location": event.location,
        "your_answer": None if event.response is CalendarResponse.OWN else event.response,
        "organizer": event.organizer_name,
        "guests": [
            _guest_line(a) for a in event.attendees or [] if not a.is_self and not a.resource
        ],
        "video_link": event.hangoutLink,
        "notes": shorten(event.description or "", EVENT_NOTES_MAX_CHARS, placeholder="…"),
        "repeats": event.recurringEventId is not None or bool(event.recurrence),
        "leaves_time_free": not event.takes_time and not event.declined_by_user,
    }
    return {**read, **{key: said for key, said in may_say.items() if said}}


def busy_hours(events: Iterable[GoogleCalendarEventResource]) -> float:
    """Return the hours the user is taken by timed events, an overlap counted once."""
    busy = sum((end - start for start, end in _taken(events)), timedelta())
    return round(busy / timedelta(hours=1), 1)


def free_time(
    events: Iterable[GoogleCalendarEventResource], start: datetime, end: datetime, least: timedelta
) -> list[FreeTime]:
    """Return the free spans as the agent reads them."""
    return [
        {"start": since.isoformat(), "end": until.isoformat()}
        for since, until in free_spans(events, start, end, least)
    ]


def free_spans(
    events: Iterable[GoogleCalendarEventResource], start: datetime, end: datetime, least: timedelta
) -> list[Span]:
    """Return the stretches from start to end that nothing takes and that last at least this long.

    Told in start's zone, which is also where a whole-day event's days begin and end.
    """
    free: list[Span] = []
    since = start
    for taken_from, taken_to in [*_taken(events, start.tzinfo), (end, end)]:
        until = min(taken_from, end)
        # As instants: two times in one zone subtract by the clock, an hour off across a clock change.
        if until.timestamp() - since.timestamp() >= least.total_seconds():
            free.append((since.astimezone(start.tzinfo), until.astimezone(start.tzinfo)))
        since = max(since, taken_to)
    return free


def _taken(
    events: Iterable[GoogleCalendarEventResource], days_in: tzinfo | None = None
) -> list[Span]:
    """Return the times the user is taken, in order and joined where they meet; whole days only in a zone."""
    spans = [_span(event, days_in) for event in events if event.takes_time]
    joined: list[Span] = []
    for start, end in sorted(span for span in spans if span is not None):
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(end, joined[-1][1]))
        else:
            joined.append((start, end))
    return joined


def _span(event: GoogleCalendarEventResource, days_in: tzinfo | None) -> Span | None:
    """Return when an event begins and ends; None for a whole day without a zone to place it in."""
    start = event.start or GoogleCalendarEventDateTime()
    end = event.end or GoogleCalendarEventDateTime()
    if start.dateTime and end.dateTime:
        return datetime.fromisoformat(start.dateTime), datetime.fromisoformat(end.dateTime)
    if start.date and end.date and days_in is not None:
        first, after = date.fromisoformat(start.date), date.fromisoformat(end.date)
        return datetime.combine(first, time(), days_in), datetime.combine(after, time(), days_in)
    return None


def bound_patch(
    bound: GoogleCalendarEventDateTime, stored: GoogleCalendarEventDateTime | None
) -> dict[str, object]:
    """Return the start/end to patch in, clearing each stored key it no longer has.

    A patch merges into the stored bound: an event moved between timed and all-day would keep both kinds.
    """
    old = cast("dict[str, object]", stored.model_dump()) if stored else {}
    return {
        **dict.fromkeys(old),
        **cast("dict[str, object]", bound.model_dump(exclude_none=True)),
    }


def moved_bounds(
    stored: GoogleCalendarEventResource,
    start: GoogleCalendarEventDateTime | None,
    end: GoogleCalendarEventDateTime | None,
) -> dict[str, object]:
    """Return the start and end to patch in; a new start alone moves the event and keeps its length."""
    if start is not None and end is None:
        end = _end_after(start, stored)
    return {
        key: bound_patch(_in_stored_zone(bound, was), was)
        for key, bound, was in (("start", start, stored.start), ("end", end, stored.end))
        if bound is not None
    }


def _in_stored_zone(
    bound: GoogleCalendarEventDateTime, was: GoogleCalendarEventDateTime | None
) -> GoogleCalendarEventDateTime:
    """Return a time with the zone the event is kept in, which Google needs for one that repeats."""
    if bound.dateTime and was is not None and was.timeZone:
        return bound.model_copy(update={"timeZone": was.timeZone})
    return bound


def _end_after(
    start: GoogleCalendarEventDateTime, stored: GoogleCalendarEventResource
) -> GoogleCalendarEventDateTime:
    """Return the end as far behind start as the stored one is; an event that changes kind gets a new event's length."""
    was_start = stored.start or GoogleCalendarEventDateTime()
    was_end = stored.end or GoogleCalendarEventDateTime()
    if start.date:
        length = timedelta(days=1)
        if was_start.date and was_end.date:
            length = date.fromisoformat(was_end.date) - date.fromisoformat(was_start.date)
        return GoogleCalendarEventDateTime(
            date=(date.fromisoformat(start.date) + length).isoformat()
        )
    length = DEFAULT_EVENT_DURATION
    if was_start.dateTime and was_end.dateTime:
        length = datetime.fromisoformat(was_end.dateTime) - datetime.fromisoformat(
            was_start.dateTime
        )
    begins = datetime.fromisoformat(start.dateTime or "")
    return GoogleCalendarEventDateTime(dateTime=(begins + length).isoformat())


def guest_list(stored: GoogleCalendarEventResource, emails: list[str]) -> list[dict[str, object]]:
    """Return the guests to write for emails; one already invited, and the user, keep their answer.

    Google replaces the list whole and takes a bare email for an invitation nobody answered.
    """
    invited = {guest.email.lower(): guest for guest in stored.attendees or [] if guest.email}
    wanted = {email.lower(): email for email in emails}
    mine = [email for email, guest in invited.items() if guest.is_self and email not in wanted]
    return [
        cast("dict[str, object]", invited[key].model_dump())
        if key in invited
        else {"email": wanted[key]}
        for key in [*mine, *wanted]
    ]
