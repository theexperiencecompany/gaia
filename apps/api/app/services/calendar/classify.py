"""What kind of calendar event this is, and how much GAIA should do about it.

The one classification owner: the spawner, the T-60 prep instruction, the T-10
packet depth and the SCAN diff all read this module. Keyword heuristics over the
title/description are the v1 rules; they live here and nowhere else.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
import hashlib
import json

from app.models.calendar_models import GoogleCalendarEventResource
from app.models.todo_models import ExternalRef, ExternalRefSource

TRAVEL_KEYWORDS = (
    "flight",
    "boarding",
    "check-in",
    "check in",
    "itinerary",
    "airport",
    "hotel",
    "train ticket",
    "rental car",
)
FOCUS_KEYWORDS = (
    "deep work",
    "focus block",
    "heads-down",
    "heads down",
    "do not disturb",
    "writing block",
    "study block",
)
DEADLINE_KEYWORDS = (
    "deadline",
    "due",
    "submit",
    "submission",
    "filing",
    "expires",
    "expiry",
)
PRIVACY_KEYWORDS = (
    "therapy",
    "therapist",
    "doctor",
    "dentist",
    "physio",
    "medical",
    "clinic",
    "vaccination",
    "lab test",
    "dating",
)
NO_PREP_KEYWORDS = ("standup", "stand-up", "all-hands", "all hands", "town hall", "townhall")


class EventKind(StrEnum):
    EXTERNAL_MEETING = "external_meeting"
    INTERNAL_MEETING = "internal_meeting"
    FOCUS = "focus"
    PERSONAL = "personal"
    TRAVEL = "travel"
    DEADLINE = "deadline"
    ALL_DAY = "all_day"


class PacketDepth(StrEnum):
    FULL = "full"
    ONE_LINER = "one_liner"
    MINIMAL = "minimal"
    SILENT = "silent"


class SkipReason(StrEnum):
    DECLINED = "declined"
    PAST = "past"
    CANCELLED = "cancelled"
    ALL_DAY = "all_day"
    BIRTHDAY = "birthday"
    OUT_OF_OFFICE = "out_of_office"
    NO_START = "no_start"


@dataclass(frozen=True)
class Classification:
    kind: EventKind
    packet_depth: PacketDepth
    prep_needed: bool
    is_all_day: bool
    is_recurring: bool
    skip_reason: SkipReason | None = None

    @property
    def should_spawn(self) -> bool:
        return self.skip_reason is None


def event_span(event: GoogleCalendarEventResource) -> tuple[datetime | None, datetime | None, bool]:
    """Return the event's (start, end, all_day) as aware datetimes; all-day dates read as UTC midnights."""
    start = event.start
    if start is None:
        return None, None, False
    if start.dateTime:
        span_start = _aware(datetime.fromisoformat(start.dateTime))
        raw_end = event.end.dateTime if event.end is not None else None
        return span_start, _aware(datetime.fromisoformat(raw_end)) if raw_end else None, False
    if start.date:
        day = date.fromisoformat(start.date)
        span_start = datetime.combine(day, time.min, tzinfo=UTC)
        raw_end = event.end.date if event.end is not None else None
        span_end = (
            datetime.combine(date.fromisoformat(raw_end), time.min, tzinfo=UTC)
            if raw_end
            else span_start + timedelta(days=1)
        )
        return span_start, span_end, True
    return None, None, False


def instance_start_iso(event: GoogleCalendarEventResource) -> str | None:
    """Return the occurrence's start, normalized so trigger and list fetches name it identically."""
    start, _, all_day = event_span(event)
    if start is None:
        return None
    if all_day and event.start is not None and event.start.date:
        return event.start.date
    return start.isoformat()


def external_ref_for(event: GoogleCalendarEventResource) -> ExternalRef | None:
    """Return the one-open-todo identity of an event instance: (event_id, instance_start)."""
    if not event.id:
        return None
    instance = instance_start_iso(event)
    if instance is None:
        return None
    return ExternalRef(
        source=ExternalRefSource.CALENDAR_EVENT,
        id=f"{event.id}:{instance}",
        account=event.calendarId,
    )


def fingerprint(event: GoogleCalendarEventResource) -> str:
    """Hash of the facts SCAN diffs: what changed about this occurrence since spawn."""
    start, end, _ = event_span(event)
    others = sorted(
        attendee.email.lower()
        for attendee in event.attendees or []
        if not attendee.is_self and not attendee.resource and attendee.email
    )
    canonical = {
        "summary": event.summary or "",
        "location": event.location or "",
        "attendees": others,
        "organizer": (event.organizer.email or "").lower() if event.organizer else "",
        "status": event.status or "",
        "start": start.isoformat() if start else "",
        "end": end.isoformat() if end else "",
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


def classify_event(event: GoogleCalendarEventResource, now: datetime) -> Classification:
    """Decide the event's kind, packet depth and whether it gets a todo at all."""
    start, end, all_day = event_span(event)
    kind, depth, prep = _kind_and_depth(event, all_day)
    result = Classification(
        kind=kind,
        packet_depth=depth,
        prep_needed=prep,
        is_all_day=all_day,
        is_recurring=bool(event.recurrence),
    )
    if event.status == "cancelled":
        return _skipped(result, SkipReason.CANCELLED)
    if event.declined_by_user:
        return _skipped(result, SkipReason.DECLINED)
    if start is None:
        return _skipped(result, SkipReason.NO_START)
    if end is not None and end <= now:
        return _skipped(result, SkipReason.PAST)
    if event.eventType == "birthday":
        return _skipped(result, SkipReason.BIRTHDAY)
    if event.eventType == "outOfOffice":
        return _skipped(result, SkipReason.OUT_OF_OFFICE)
    if all_day and kind is not EventKind.DEADLINE:
        return _skipped(result, SkipReason.ALL_DAY)
    return result


def _skipped(result: Classification, reason: SkipReason) -> Classification:
    return Classification(
        kind=result.kind,
        packet_depth=result.packet_depth,
        prep_needed=False,
        is_all_day=result.is_all_day,
        is_recurring=result.is_recurring,
        skip_reason=reason,
    )


def _kind_and_depth(
    event: GoogleCalendarEventResource, all_day: bool
) -> tuple[EventKind, PacketDepth, bool]:
    text = f"{event.summary or ''} {event.description or ''}".lower()
    others = [
        attendee
        for attendee in event.attendees or []
        if not attendee.is_self and not attendee.resource
    ]
    if all_day:
        result = (
            (EventKind.DEADLINE, PacketDepth.ONE_LINER, False)
            if _contains(text, DEADLINE_KEYWORDS)
            else (EventKind.ALL_DAY, PacketDepth.SILENT, False)
        )
    elif _contains(text, TRAVEL_KEYWORDS):
        result = (EventKind.TRAVEL, PacketDepth.FULL, True)
    elif not others:
        result = _solo_kind_and_depth(text)
    else:
        kind = EventKind.EXTERNAL_MEETING if _is_external(event) else EventKind.INTERNAL_MEETING
        result = _meeting_kind_and_depth(text, kind)
    return result


def _solo_kind_and_depth(text: str) -> tuple[EventKind, PacketDepth, bool]:
    if _contains(text, FOCUS_KEYWORDS):
        return EventKind.FOCUS, PacketDepth.SILENT, False
    if _contains(text, PRIVACY_KEYWORDS):
        return EventKind.PERSONAL, PacketDepth.MINIMAL, False
    return EventKind.PERSONAL, PacketDepth.ONE_LINER, False


def _meeting_kind_and_depth(text: str, kind: EventKind) -> tuple[EventKind, PacketDepth, bool]:
    if _contains(text, PRIVACY_KEYWORDS):
        return kind, PacketDepth.MINIMAL, False
    if _contains(text, NO_PREP_KEYWORDS):
        return kind, PacketDepth.ONE_LINER, False
    return kind, PacketDepth.FULL, True


def _is_external(event: GoogleCalendarEventResource) -> bool:
    """Whether anyone besides the user is from outside their own domain."""
    self_domain = _self_domain(event)
    organizer = event.organizer
    if organizer is not None and not organizer.is_self:
        if self_domain is None or _domain(organizer.email) != self_domain:
            return True
    if self_domain is None:
        return organizer is None or not organizer.is_self
    return any(
        _domain(attendee.email) != self_domain
        for attendee in event.attendees or []
        if not attendee.is_self and not attendee.resource
    )


def _self_domain(event: GoogleCalendarEventResource) -> str | None:
    organizer = event.organizer
    if organizer is not None and organizer.is_self and organizer.email:
        return _domain(organizer.email)
    mine = next(
        (a for a in event.attendees or [] if a.is_self and a.email),
        None,
    )
    return _domain(mine.email) if mine is not None else None


def _domain(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    return email.rsplit("@", 1)[-1].lower()


def _contains(text: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in text for keyword in keywords)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
