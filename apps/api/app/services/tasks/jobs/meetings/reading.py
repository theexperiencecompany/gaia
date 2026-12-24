"""The meetings a run is about, as they are now, and where to join each."""

from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException

from app.models.calendar_models import GoogleCalendarEventResource
from app.models.composio_schemas.google_calendar import GoogleCalendarEventStartingSoonPayload
from app.models.integrations.google_meet import GoogleMeetEvent
from app.services.calendar_service import read_calendar_event
from app.services.tasks.jobs.shape import JobRun
from app.utils.errors import AppError
from shared.py.wide_events import log

_VIDEO = "video"


@dataclass(frozen=True, slots=True)
class Guest:
    """Someone else in a meeting, by their name on the invite or in their address."""

    name: str
    email: str


@dataclass(frozen=True, slots=True)
class Meeting:
    """A meeting about to start."""

    id: str
    title: str
    starts_at: datetime
    #: A link to join, or the place it is held at; empty when it names neither.
    where: str
    #: The place alone, as the calendar has it; empty when it names none.
    place: str
    description: str
    #: Everyone else in it.
    others: tuple[Guest, ...]

    @property
    def occasion(self) -> str:
        """Name this very start of it, so moved to another time it is told of again."""
        return f"{self.id}:{self.starts_at.isoformat()}"


async def meetings_of(wake: JobRun) -> list[Meeting]:
    """Return what the run's events say is about to start; one cancelled or moved since is left out."""
    found: dict[str, Meeting] = {}
    for event in wake.events:
        told = GoogleCalendarEventStartingSoonPayload.model_validate(event.payload or {})
        meeting = await _as_it_is(wake.task.user_id, told)
        if meeting is not None:
            found.setdefault(meeting.id, meeting)
    return list(found.values())


async def _as_it_is(user_id: str, told: GoogleCalendarEventStartingSoonPayload) -> Meeting | None:
    starts_at = _starts_at(told)
    if told.event_id is None or starts_at is None:
        raise ValueError("a meeting was said to start soon without its id or its time")
    try:
        event = await read_calendar_event(user_id, told.calendar_id or "primary", told.event_id)
    except (AppError, HTTPException) as error:
        # What the event itself said is still worth saying in time.
        log.warning("meetings.event_unread", error_type=type(error).__name__)
        event = _from_what_was_told(told)
    if event is None:
        return None
    now_starts = event.start.dateTime if event.start is not None else None
    if now_starts is not None and datetime.fromisoformat(now_starts) != starts_at:
        # Moved: its new time brings an event of its own.
        return None
    place = (event.location or "").strip()
    return Meeting(
        id=told.event_id,
        title=(event.summary or told.summary or "Untitled event").strip(),
        starts_at=starts_at,
        where=told.hangout_link or _video_link(event) or place,
        place="" if "://" in place else place,
        description=(event.description or "").strip(),
        others=tuple(
            Guest(person.displayName or person.email.rpartition("@")[0], person.email)
            for person in event.attendees or []
            if person.email and not person.is_self and not person.resource
        ),
    )


def _starts_at(told: GoogleCalendarEventStartingSoonPayload) -> datetime | None:
    if told.start_time is not None:
        return datetime.fromisoformat(told.start_time)
    if told.start_timestamp is not None:
        return datetime.fromtimestamp(told.start_timestamp, UTC)
    return None


def _from_what_was_told(
    told: GoogleCalendarEventStartingSoonPayload,
) -> GoogleCalendarEventResource:
    return GoogleCalendarEventResource.model_validate(
        {
            "summary": told.summary,
            "description": told.description,
            "location": told.location,
            "attendees": told.attendees,
        }
    )


def _video_link(event: GoogleCalendarEventResource) -> str | None:
    """Return the link of a call that is not Google's own, like Zoom's."""
    held = GoogleMeetEvent.model_validate(event.model_dump()).conferenceData
    points = held.entryPoints if held is not None else []
    return next(
        (point.uri for point in points if point.entryPointType == _VIDEO and point.uri), None
    )
