"""Turn booking mail and .ics invites into one typed booking, or nothing.

The one extraction owner for the calendar spine: the Gmail realtime path and
the Inbox desk tool call this module, so a confirmation gets the same verdict
however it arrives. Deterministic on purpose: explicit times in the mail or
nothing, never a guessed date. A booking the mail cannot pin to a start is
not extracted at all (the desk backstop still shows the user the mail).
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from email.utils import parseaddr
from enum import StrEnum
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict

_MONTHS = {
    name: index
    for index, name in enumerate(
        (
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ),
        start=1,
    )
}
_MONTHS.update({name[:3]: number for name, number in list(_MONTHS.items())})

_ISO_DT_RE = re.compile(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2})?)(Z|[+-]\d{2}:?\d{2})?")
_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")
_LONG_DATE_RE = re.compile(
    r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})"
    r"|([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})",
    re.IGNORECASE,
)
_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp][Mm])?")
_REF_RE = re.compile(
    r"(?:confirmation(?:\s+(?:number|code|#))?|booking\s+(?:reference|number|code|#)|"
    r"order\s+#|pnr|reference(?:\s+number)?)\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{2,})",
    re.IGNORECASE,
)
_BUILDER_LABELS = (
    "departs",
    "departure",
    "starts",
    "start",
    "check-in",
    "check in",
    "date",
    "appointment",
    "reservation for",
    "table for",
    "pickup",
    "pick-up",
)
_END_LABELS = ("arrives", "arrival", "ends", "end", "check-out", "checkout", "returns", "return")

#: Sender tokens that mark a mailbox as a machine, never a person proposing a meeting.
AUTOMATED_SENDER_TOKENS = (
    "no-reply",
    "noreply",
    "do-not-reply",
    "donotreply",
    "notifications@",
    "notification@",
    "alerts@",
    "mailer@",
    "system@",
    "automated@",
    "reservations@",
    "appointments@",
    "booking@",
    "bookings@",
    "confirmations@",
    "confirmation@",
    "tickets@",
)
_CONFIRMATION_WORDS = (
    "confirmed",
    "confirmation",
    "booking reference",
    "order #",
    "your reservation",
    "your flight",
    "e-ticket",
    "itinerary",
    "booking number",
    "reservation code",
)

#: How long a booking lasts when the mail names only its start, per kind.
_DEFAULT_DURATIONS: dict[str, timedelta] = {
    "flight": timedelta(hours=3),
    "hotel": timedelta(days=1),
    "rental_car": timedelta(hours=1),
    "train": timedelta(hours=2),
    "restaurant_reservation": timedelta(hours=2),
    "ticket": timedelta(hours=3),
    "appointment": timedelta(hours=1),
    "deadline": timedelta(days=1),
    "meeting_request": timedelta(hours=1),
    "ics_event": timedelta(hours=1),
}


class BookingKind(StrEnum):
    FLIGHT = "flight"
    HOTEL = "hotel"
    RENTAL_CAR = "rental_car"
    TRAIN = "train"
    RESTAURANT_RESERVATION = "restaurant_reservation"
    TICKET = "ticket"
    APPOINTMENT = "appointment"
    DEADLINE = "deadline"
    MEETING_REQUEST = "meeting_request"
    BOOKING_CHANGE = "booking_change"
    BOOKING_CANCELLED = "booking_cancelled"
    ICS_EVENT = "ics_event"


class ExtractedBooking(BaseModel):
    """One booking-shaped fact read out of a mail: kind, when, where, and how sure we are."""

    model_config = ConfigDict(frozen=True)

    kind: BookingKind
    summary: str
    start: datetime | None = None
    end: datetime | None = None
    all_day: bool = False
    timezone: str | None = None
    location: str | None = None
    organizer_email: str | None = None
    provider: str | None = None
    confirmation_ref: str | None = None
    #: Provider-sent confirmation of the user's own booking; the ingest path may add it.
    provider_confirmed: bool = False
    #: A person sent this and is asking to meet, so it may only ever be proposed.
    is_person_sent: bool = False
    source: str = "gmail"


@dataclass(frozen=True)
class IcsEvent:
    """One VEVENT read out of an invite file; times are aware datetimes (UTC when the file floats)."""

    uid: str | None
    summary: str
    start: datetime | None
    end: datetime | None
    all_day: bool
    location: str | None
    organizer_email: str | None
    attendee_emails: tuple[str, ...]
    cancelled: bool


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _iso_candidates(text: str) -> list[tuple[int, datetime, bool]]:
    """(position, when, all_day) for every ISO date/time in the text, in order."""
    found: list[tuple[int, datetime, bool]] = []
    covered: list[tuple[int, int]] = []
    for match in _ISO_DT_RE.finditer(text):
        raw = match.group(0).replace(" ", "T")
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            continue
        found.append((match.start(), _aware(parsed), False))
        covered.append((match.start(), match.end()))
    for match in _ISO_DATE_RE.finditer(text):
        if any(start <= match.start() < end for start, end in covered):
            continue
        try:
            day = date.fromisoformat(match.group(1))
        except ValueError:
            continue
        found.append((match.start(), datetime.combine(day, time.min, tzinfo=UTC), True))
    return sorted(found)


def _long_date_candidates(text: str) -> list[tuple[int, datetime, bool]]:
    """Dates spelled out ("20 January 2026", "January 20, 2026"), with a nearby clock time."""
    found: list[tuple[int, datetime, bool]] = []
    for match in _LONG_DATE_RE.finditer(text):
        if match.group(2):
            day_num, month_name, year = match.group(1), match.group(2), match.group(3)
        else:
            month_name, day_num, year = match.group(4), match.group(5), match.group(6)
        month = _MONTHS.get(month_name.lower()) or _MONTHS.get(month_name.lower()[:3])
        if month is None:
            continue
        try:
            day = date(int(year), month, int(day_num))
        except ValueError:
            continue
        hour, minute = 0, 0
        time_match = _TIME_RE.search(text[match.end() : match.end() + 24])
        if time_match:
            hour, minute = _clock(time_match)
        found.append(
            (
                match.start(),
                datetime.combine(day, time(hour, minute), tzinfo=UTC),
                hour == 0 and minute == 0,
            )
        )
    return found


def _clock(match: re.Match[str]) -> tuple[int, int]:
    hour = int(match.group(1))
    minute = int(match.group(2))
    meridiem = match.group(3)
    if meridiem:
        if meridiem.lower() == "pm" and hour < 12:
            hour += 12
        elif meridiem.lower() == "am" and hour == 12:
            hour = 0
    return hour, minute


def _labelled(text: str, labels: tuple[str, ...]) -> int:
    """Position of the first line carrying any label, or -1."""
    lowered = text.lower()
    positions = [lowered.find(label) for label in labels]
    present = [position for position in positions if position >= 0]
    return min(present) if present else -1


#: (kind, any-of phrases, any-of required phrases) in priority order; most specific booking wins.
_KIND_RULES: tuple[tuple[BookingKind, tuple[str, ...], tuple[str, ...]], ...] = (
    (BookingKind.BOOKING_CANCELLED, ("cancelled", "canceled", "cancellation"), ()),
    (
        BookingKind.BOOKING_CHANGE,
        (
            "rescheduled",
            "flight changed",
            "booking updated",
            "reservation changed",
            "new departure",
            "gate changed",
            "schedule change",
        ),
        (),
    ),
    (BookingKind.FLIGHT, ("flight", "boarding pass", "departure"), ()),
    (BookingKind.HOTEL, ("hotel", "check-in confirmed", "your stay"), ()),
    (BookingKind.RENTAL_CAR, ("rental car", "car hire", "car rental"), ()),
    (BookingKind.TRAIN, ("train ticket", "train reservation"), ()),
    (BookingKind.TRAIN, ("e-ticket",), ("train",)),
    (
        BookingKind.RESTAURANT_RESERVATION,
        ("table for", "restaurant reservation", "dinner reservation", "reservation confirmed"),
        (),
    ),
    (BookingKind.APPOINTMENT, ("appointment",), ("confirmed", "reminder", "booked")),
    (BookingKind.TICKET, ("ticket", "order confirmation"), ("confirmed",)),
    (
        BookingKind.DEADLINE,
        ("deadline", "due by", "submit by", "payment due", "must be submitted"),
        (),
    ),
    (
        BookingKind.MEETING_REQUEST,
        (
            "can we meet",
            "let's meet",
            "schedule a call",
            "are you free",
            "meeting request",
            "propose a call",
            "hop on a call",
        ),
        (),
    ),
)


def _kind_of(text: str) -> BookingKind | None:
    """Classify the mail's shape from its words; most specific booking wins."""
    for kind, phrases, required in _KIND_RULES:
        if any(phrase in text for phrase in phrases) and (
            not required or any(word in text for word in required)
        ):
            return kind
    return None


def _candidates(text: str) -> list[tuple[int, datetime, bool]]:
    """Every date the mail names, in order, with the same instant read once."""
    ordered = sorted(_iso_candidates(text) + _long_date_candidates(text))
    deduped: list[tuple[int, datetime, bool]] = []
    for candidate in ordered:
        if deduped and candidate[1] == deduped[-1][1]:
            continue
        deduped.append(candidate)
    return deduped


def _span(
    text: str, candidates: list[tuple[int, datetime, bool]], kind: BookingKind
) -> tuple[datetime, datetime, bool]:
    """Pick the booking's start and end from its named dates, labels first."""
    start_pos = _labelled(text, _BUILDER_LABELS)
    start_candidate = candidates[0]
    if start_pos >= 0:
        after = [c for c in candidates if c[0] >= start_pos]
        if after:
            start_candidate = after[0]
    _pos, start, all_day = start_candidate
    later = [c for c in candidates if c[1] > start]
    end: datetime | None = None
    if later:
        end_candidate = later[0]
        end_pos = _labelled(text, _END_LABELS)
        if end_pos >= 0:
            labelled = [c for c in later if c[0] >= end_pos]
            if labelled:
                end_candidate = labelled[0]
        end = end_candidate[1]
    if end is None:
        end = start + _DEFAULT_DURATIONS.get(kind.value, timedelta(hours=1))
    if kind is BookingKind.DEADLINE and not _start_was_all_day(candidates, start):
        all_day = _is_midnight(start)
    return start, end, all_day


def extract_booking(
    *, sender: str, subject: str, body: str, now: datetime
) -> ExtractedBooking | None:
    """Read one booking out of a mail, or None when the mail pins nothing specific.

    The now parameter anchors nothing (extraction is timeless); the ingest
    path owns the future-only rule. It is a parameter so fixtures pin one clock.
    """
    del now
    _name, address = parseaddr(sender)
    address = address or sender
    text = f"{subject}\n{body}"
    lowered = text.lower()
    kind = _kind_of(lowered)
    if kind is None:
        return None
    candidates = _candidates(text)
    is_cancel = kind is BookingKind.BOOKING_CANCELLED
    if not candidates and not is_cancel:
        return None
    ref_match = _REF_RE.search(text)
    confirmation_ref = ref_match.group(1) if ref_match else None
    if is_cancel and confirmation_ref is None and not candidates:
        return None
    start: datetime | None = None
    end: datetime | None = None
    all_day = False
    if candidates:
        start, end, all_day = _span(text, candidates, kind)

    automated = not address or any(token in address.lower() for token in AUTOMATED_SENDER_TOKENS)
    domain = address.rpartition("@")[2].lower() if "@" in address else None
    confirmed_language = any(word in lowered for word in _CONFIRMATION_WORDS)
    provider_confirmed = bool(
        automated
        and confirmed_language
        and kind
        not in (
            BookingKind.MEETING_REQUEST,
            BookingKind.DEADLINE,
            BookingKind.BOOKING_CHANGE,
            BookingKind.BOOKING_CANCELLED,
        )
    )
    is_person = not automated and not provider_confirmed
    summary = _summary_for(kind, subject, start)
    return ExtractedBooking(
        kind=kind,
        summary=summary,
        start=start,
        end=end,
        all_day=all_day,
        location=_location_line(body),
        organizer_email=address.lower() if is_person and address else None,
        provider=domain,
        confirmation_ref=confirmation_ref,
        provider_confirmed=provider_confirmed,
        is_person_sent=is_person and kind is BookingKind.MEETING_REQUEST,
    )


def _start_was_all_day(candidates: list[tuple[int, datetime, bool]], start: datetime) -> bool:
    return any(when == start and all_day for _pos, when, all_day in candidates)


def _is_midnight(value: datetime) -> bool:
    return (value.hour, value.minute, value.second) == (0, 0, 0)


def _summary_for(kind: BookingKind, subject: str, start: datetime | None) -> str:
    clean = subject.strip()
    for prefix in ("re:", "fwd:", "fw:"):
        if clean.lower().startswith(prefix):
            clean = clean[len(prefix) :].strip()
    if clean:
        return clean[:120]
    label = kind.value.replace("_", " ").title()
    return f"{label} booking" if start else label


def _location_line(body: str) -> str | None:
    for line in body.splitlines():
        lowered = line.lower()
        if any(label in lowered for label in ("location:", "venue:", "address:", "pickup:")):
            value = line.split(":", 1)[-1].strip()
            if value:
                return value[:200]
    return None


def _ics_value(raw: str) -> str:
    return (
        raw.replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
    )


def _ics_datetime(value: str, params: dict[str, str]) -> tuple[datetime | None, bool]:
    value = value.strip()
    if re.fullmatch(r"\d{8}", value):
        return datetime(int(value[0:4]), int(value[4:6]), int(value[6:8]), tzinfo=UTC), True
    match = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z)?", value)
    if match is None:
        return None, False
    year, month, day, hour, minute = (int(match.group(index)) for index in range(1, 6))
    second = int(match.group(6)) if match.group(6) else 0
    tzid = next((val for key, val in params.items() if key == "TZID"), None)
    zone: tzinfo = UTC
    if tzid and not match.group(7):
        try:
            zone = ZoneInfo(tzid)
        except (ZoneInfoNotFoundError, ValueError):
            zone = UTC
    try:
        return datetime(year, month, day, hour, minute, second, tzinfo=zone), False
    except ValueError:
        return None, False


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in re.split(r"\r\n|\n|\r", text):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw.strip():
            lines.append(raw)
    return lines


def _split_prop(line: str) -> tuple[str, dict[str, str], str]:
    head, _, value = line.partition(":")
    parts = head.split(";")
    params: dict[str, str] = {}
    for part in parts[1:]:
        key, _, param_value = part.partition("=")
        params[key.upper()] = param_value.strip().strip('"')
    return parts[0].strip().upper(), params, value


@dataclass
class _IcsBuilder:
    """One VEVENT being read: its properties by name, attendees in order."""

    props: dict[str, tuple[dict[str, str], str]] = field(default_factory=dict)
    attendees: list[str] = field(default_factory=list)


def parse_ics(text: str) -> list[IcsEvent]:
    """Read every VEVENT out of an invite file; malformed events are skipped, never invented."""
    events: list[IcsEvent] = []
    current: _IcsBuilder | None = None
    for line in _unfold(text):
        marker = line.strip().upper()
        if marker == "BEGIN:VEVENT":
            current = _IcsBuilder(props={}, attendees=[])
            continue
        if marker == "END:VEVENT":
            if current is not None:
                event = _ics_event(current)
                if event is not None:
                    events.append(event)
            current = None
            continue
        if current is None:
            continue
        name, params, value = _split_prop(line)
        if name == "ATTENDEE":
            email = value.strip()
            if email.lower().startswith("mailto:"):
                email = email[7:]
            if email:
                current.attendees.append(email.lower())
            continue
        current.props[name] = (params, value)
    return events


def _prop(builder: _IcsBuilder, name: str) -> tuple[dict[str, str], str] | None:
    """One property of the event being read; property names are file data, hence the variable key."""
    return builder.props.get(name)


def _ics_event(builder: _IcsBuilder) -> IcsEvent | None:
    summary_prop = _prop(builder, "SUMMARY")
    summary = _ics_value(summary_prop[1]) if summary_prop else ""
    start_prop = _prop(builder, "DTSTART")
    end_prop = _prop(builder, "DTEND")
    if start_prop is None:
        return None
    start, all_day = _ics_datetime(start_prop[1], start_prop[0])
    if start is None:
        return None
    end: datetime | None = None
    if end_prop is not None:
        end, _end_all_day = _ics_datetime(end_prop[1], end_prop[0])
    if end is None:
        end = start + timedelta(days=1)
    uid_prop = _prop(builder, "UID")
    location_prop = _prop(builder, "LOCATION")
    organizer_prop = _prop(builder, "ORGANIZER")
    status_prop = _prop(builder, "STATUS")
    organizer_email = None
    if organizer_prop is not None:
        organizer = organizer_prop[1].strip()
        organizer_email = (
            organizer[7:].lower() if organizer.lower().startswith("mailto:") else organizer.lower()
        )
    return IcsEvent(
        uid=_ics_value(uid_prop[1]) if uid_prop else None,
        summary=summary or "Calendar invite",
        start=start,
        end=end,
        all_day=all_day,
        location=_ics_value(location_prop[1]) if location_prop else None,
        organizer_email=organizer_email or None,
        attendee_emails=tuple(builder.attendees),
        cancelled=bool(status_prop and status_prop[1].strip().upper() == "CANCELLED"),
    )


def booking_from_ics(event: IcsEvent) -> ExtractedBooking:
    """Return the booking for one invite: a proposal until confirmed, its UID the dedupe ref."""
    return ExtractedBooking(
        kind=BookingKind.ICS_EVENT,
        summary=event.summary,
        start=event.start,
        end=event.end,
        all_day=event.all_day,
        location=event.location,
        organizer_email=event.organizer_email,
        confirmation_ref=event.uid,
        provider_confirmed=False,
        is_person_sent=True,
        source="ics",
    )
