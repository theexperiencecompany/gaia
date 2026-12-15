"""Read VEVENTs out of an .ics invite file.

Deterministic, because an invite file is already a structured event: the desk
LLM decides that a mail's invite file should become a proposal, and this module
turns the file into typed events; no LLM is wasted on parsing iCalendar.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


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
