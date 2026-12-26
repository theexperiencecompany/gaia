"""An invented Google Calendar behind the real tools.

GAIA's own calendar tools run over this module's answer to Google's REST API, and the tools Composio
hosts are answered here too (core/fake_app.py). The refusals are Google's own: a time range that ends
before it starts, a repeating event with no time zone, a calendar the user can only read.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from itertools import pairwise
from pathlib import Path
import re
from typing import TYPE_CHECKING, cast
from unittest.mock import patch
from urllib.parse import unquote
import uuid
from zoneinfo import ZoneInfo

from dateutil.parser import isoparse
from dateutil.rrule import rrule, rruleset, rrulestr
from pydantic import BaseModel, ConfigDict, Field
import yaml

from app.utils.errors import AppError
from scripts.evals.core.fake_app import Arguments, FakeApp, Handler, RefusalError, Reply

if TYPE_CHECKING:
    from app.services.composio.langchain_composio_service import ComposioClient
    from app.services.composio.proxy_client import ProxyRequest

CALENDAR_DIR = Path(__file__).resolve().parent.parent / "data" / "capability" / "calendar"
MY_EMAIL = "user@gaia.local"
PRIMARY = "primary"
#: How far a repeating event is unrolled when a read names no end.
_HORIZON = timedelta(days=365)
_PAGE = 250
#: How the id of one instance of a repeating event ends: the UTC start the rule gave it.
_INSTANCE_AT = "%Y%m%dT%H%M%SZ"

#: One event as Google stores and returns it.
Resource = dict[str, object]


class _AgendaEvent(BaseModel):
    """One committed event of calendar/agenda.yaml, dated by days from today."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    day: int
    #: Its start by the user's clock; without one it lasts all day.
    at: time | None = None
    minutes: int = 30
    days: int = 1
    calendar: str = PRIMARY
    repeats: str | None = None
    where: str | None = None
    notes: str | None = None
    organizer: str = MY_EMAIL
    #: Each guest's email and answer, the user's own among them when they were invited.
    guests: dict[str, str] = Field(default_factory=dict)
    #: Whether it leaves the user's time free.
    free: bool = False


class _AgendaCalendar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    role: str = "owner"


class _Agenda(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone: str
    calendars: list[_AgendaCalendar]
    events: list[_AgendaEvent]


def _agenda() -> _Agenda:
    return _Agenda.model_validate(yaml.safe_load((CALENDAR_DIR / "agenda.yaml").read_text()))


#: The clock the calendar's user lives by, which their GAIA profile carries too.
TIMEZONE = _agenda().timezone


def _name_of(email: str) -> str:
    """Return the display name Google shows for a guest: "priya.shah@x.io" is Priya Shah."""
    return email.partition("@")[0].replace(".", " ").title()


def _on_the_clock(stamp: str, named: ZoneInfo, home: ZoneInfo) -> datetime:
    """Return a stamp of a recurrence line as the wall clock at home reads it; one ending in Z is UTC."""
    zone = UTC if stamp.endswith("Z") else named
    at = datetime.strptime(stamp.rstrip("Z"), "%Y%m%dT%H%M%S").replace(tzinfo=zone)
    return at.astimezone(home).replace(tzinfo=None)


def _occurrences(lines: Iterable[str], starts: datetime, home: ZoneInfo) -> Iterable[datetime]:
    """Unroll an event's recurrence lines on its own wall clock: what its rules and dates give, less the exceptions."""
    dates = rruleset()
    for line in lines:
        name, _, value = line.partition(":")
        kind, *params = name.split(";")
        if kind == "RRULE":
            until = re.sub(
                r"(?<=UNTIL=)\d{8}T\d{6}Z",
                lambda found: f"{_on_the_clock(found[0], home, home):%Y%m%dT%H%M%S}",
                value,
            )
            dates.rrule(cast(rrule, rrulestr(until, dtstart=starts)))
            continue
        zone = next((ZoneInfo(p.removeprefix("TZID=")) for p in params if p[:5] == "TZID="), home)
        for stamp in value.split(","):
            # A date alone names the occurrence of that day.
            at = _on_the_clock(stamp if "T" in stamp else f"{stamp}T{starts:%H%M%S}", zone, home)
            (dates.exdate if kind == "EXDATE" else dates.rdate)(at)
    return dates


def _person(email: str) -> Resource:
    return {"email": email, "displayName": _name_of(email)} | (
        {"self": True} if email == MY_EMAIL else {}
    )


@dataclass
class Calendar:
    """One calendar in the user's list."""

    id: str
    name: str
    role: str
    primary: bool
    zone: ZoneInfo
    events: dict[str, Resource] = field(default_factory=dict)
    #: What became of single instances of a repeating event, by instance id; None is cancelled.
    changed: dict[str, Resource | None] = field(default_factory=dict)

    def entry(self) -> Reply:
        """Return it as Google's calendarList resource."""
        return {
            "kind": "calendar#calendarListEntry",
            "id": self.id,
            "summary": self.name,
            "timeZone": str(self.zone),
            "backgroundColor": "#9fe1e7",
            "accessRole": self.role,
            "selected": True,
        } | ({"primary": True} if self.primary else {})

    def moment(self, bound: object) -> datetime:
        """Return the instant an event's start or end names; a whole day begins at midnight here."""
        edge = cast("dict[str, str]", bound)
        if "dateTime" not in edge:
            return datetime.combine(date.fromisoformat(edge["date"]), time(), self.zone)
        at = isoparse(edge["dateTime"])
        return (
            at if at.tzinfo else at.replace(tzinfo=ZoneInfo(edge.get("timeZone", str(self.zone))))
        )

    def _instances(self, event: Resource, until: datetime) -> list[Resource]:
        """Unroll one stored event into what a read lists."""
        lines = cast("list[str]", event.get("recurrence") or [])
        if not lines:
            return [event]
        start, end = self.moment(event["start"]), self.moment(event["end"])
        # On the wall clock of the event's own zone, so a 9:00 there stays 9:00 across a clock change.
        home = ZoneInfo(str(cast("Resource", event["start"]).get("timeZone") or self.zone))
        found: list[Resource] = []
        for at in _occurrences(lines, start.astimezone(home).replace(tzinfo=None), home):
            begins = at.replace(tzinfo=home)
            if begins > until:
                break
            instance = f"{event['id']}_{begins.astimezone(UTC):{_INSTANCE_AT}}"
            if instance in self.changed:
                continue
            plain = {k: v for k, v in event.items() if k != "recurrence"} | {
                "id": instance,
                "recurringEventId": event["id"],
                "originalStartTime": self._timed(begins),
                "start": self._timed(begins),
                "end": self._timed(begins + (end - start)),
            }
            found.append(plain)
        # A changed instance is wherever it was moved to, not at the time the rule gives it.
        moved = [one for one in self.changed.values() if one is not None]
        return found + [one for one in moved if one["recurringEventId"] == event["id"]]

    def _timed(self, at: datetime) -> Resource:
        return {"dateTime": at.astimezone(self.zone).isoformat(), "timeZone": str(self.zone)}

    def between(self, start: datetime | None, end: datetime | None) -> list[Resource]:
        """Return what overlaps the range, in the order it starts, repeating events unrolled."""
        until = end or datetime.now(UTC) + _HORIZON
        listed = [
            one
            for event in self.events.values()
            for one in self._instances(event, until)
            if self.moment(one["start"]) < until
            and (start is None or self.moment(one["end"]) > start)
        ]
        return sorted(listed, key=lambda one: self.moment(one["start"]))

    def unexpanded(self, start: datetime | None, end: datetime | None) -> list[Resource]:
        """Return the range as Google lists it with singleEvents off: a series once, beside the days of it that differ."""
        listed: dict[str, Resource] = {}
        for one in self.between(start, end):
            series = str(one.get("recurringEventId") or "")
            if series:
                listed.setdefault(series, self.events[series])
            if not series or one["id"] in self.changed:
                listed[str(one["id"])] = one
        for instance, now in self.changed.items():
            series, _, at = instance.rpartition("_")
            was = datetime.strptime(at, _INSTANCE_AT).replace(tzinfo=UTC)
            if now is None and (start is None or was >= start) and (end is None or was < end):
                listed[instance] = {
                    "kind": "calendar#event",
                    "id": instance,
                    "status": "cancelled",
                    "recurringEventId": series,
                    "originalStartTime": self._timed(was),
                }
        return list(listed.values())

    def get(self, event_id: str) -> Resource:
        if event_id in self.events:
            return self.events[event_id]
        if changed := self.changed.get(event_id):
            return changed
        series = self.events.get(event_id.rpartition("_")[0])
        if series is not None:
            until = datetime.now(UTC) + _HORIZON
            for one in self._instances(series, until):
                if one["id"] == event_id:
                    return one
        raise AppError(message="Not Found", status_code=404)

    def put(self, event_id: str, event: Resource) -> Resource:
        """Store an event, or one instance of a repeating one, as Google would accept it."""
        self._writable()
        start, end = event.get("start"), event.get("end")
        if not start or not end:
            raise AppError(message="Missing end time.", status_code=400)
        # A field sent as null is one the event does not have.
        start, end = ({k: v for k, v in cast("Resource", e).items() if v} for e in (start, end))
        event = event | {"start": start, "end": end}
        kinds = [{"date", "dateTime"} & set(edge) for edge in (start, end)]
        if any(len(kind) != 1 for kind in kinds) or kinds[0] != kinds[1]:
            raise AppError(
                message="Start and end times must either both be date or both be dateTime.",
                status_code=400,
            )
        if self.moment(start) >= self.moment(end):
            raise AppError(message="The specified time range is empty.", status_code=400)
        if event.get("recurrence") and not all(
            "date" in edge or "timeZone" in edge for edge in (start, end)
        ):
            raise AppError(message="Missing time zone definition for start time.", status_code=400)
        if event.get("recurringEventId"):
            self.changed[event_id] = event
        else:
            self.events[event_id] = event
        return event

    def patch(self, event_id: str, changes: Resource) -> Resource:
        """Change what is named: a start or end is merged and null clears, a guest list is replaced whole."""
        before = self.get(event_id)
        after = before | changes
        for edge in ("start", "end"):
            if edge in changes:
                after[edge] = cast("Resource", before[edge]) | cast("Resource", changes[edge])
        if "attendees" in changes:
            after["attendees"] = _guests(changes["attendees"])
        return self.put(event_id, after)

    def add(self, given: Resource) -> Resource:
        event_id = uuid.uuid4().hex[:20]
        event = {
            "kind": "calendar#event",
            "id": event_id,
            "status": "confirmed",
            "htmlLink": f"https://www.google.com/calendar/event?eid={event_id}",
            "organizer": _person(MY_EMAIL),
            "eventType": "default",
            **given,
            "start": self._stamped(cast("Resource", given.get("start") or {})),
            "end": self._stamped(cast("Resource", given.get("end") or {})),
        }
        if given.get("attendees"):
            event["attendees"] = _guests(given["attendees"])
        if given.get("conferenceData"):
            event["hangoutLink"] = "https://meet.google.com/abc-defg-hij"
        return self.put(event_id, event)

    def delete(self, event_id: str) -> None:
        self._writable()
        event = self.get(event_id)
        if event.get("recurringEventId"):
            self.changed[event_id] = None
        else:
            del self.events[event_id]
            self.changed = {
                instance: now
                for instance, now in self.changed.items()
                if instance.rpartition("_")[0] != event_id
            }

    def _stamped(self, edge: Resource) -> Resource:
        """Return a start or end with the calendar's own zone where the writer named none."""
        return (
            edge | {"timeZone": str(self.zone)}
            if "dateTime" in edge and "timeZone" not in edge
            else edge
        )

    def _writable(self) -> None:
        if self.role not in ("owner", "writer"):
            raise AppError(
                message="You need to have writer access to this calendar.", status_code=403
            )


def _guests(given: object) -> list[Resource]:
    """Return a guest list as Google stores one: an answer nobody states is needsAction."""
    return [
        _person(str(guest["email"])) | {"responseStatus": "needsAction"} | guest
        for guest in _named_by("email", given)
    ]


def _named_by(key: str, given: object) -> list[Resource]:
    """Return the resources a list names, each written whole or by its key alone."""
    items = cast("list[str | Resource]", given)
    return [{key: item} if isinstance(item, str) else item for item in items]


class Calendars:
    """One user's calendars."""

    def __init__(self, agenda: _Agenda) -> None:
        zone = ZoneInfo(agenda.timezone)
        self.zone = zone
        self.all = [
            Calendar(c.id, c.name, c.role, primary=index == 0, zone=zone)
            for index, c in enumerate(agenda.calendars)
        ]
        today = datetime.now(zone).date()
        for planned in agenda.events:
            self.named(planned.calendar).events[planned.id] = _stored(planned, today, zone)

    def named(self, calendar_id: str) -> Calendar:
        wanted = calendar_id.lower()
        for calendar in self.all:
            if calendar.id.lower() == wanted or (calendar.primary and wanted == PRIMARY):
                return calendar
        raise AppError(message="Not Found", status_code=404)


def _stored(planned: _AgendaEvent, today: date, zone: ZoneInfo) -> Resource:
    first = today + timedelta(days=planned.day)
    if planned.at is None:
        start: Resource = {"date": first.isoformat()}
        end: Resource = {"date": (first + timedelta(days=planned.days)).isoformat()}
    else:
        begins = datetime.combine(first, planned.at, zone)
        start, end = (
            {"dateTime": at.isoformat(), "timeZone": str(zone)}
            for at in (begins, begins + timedelta(minutes=planned.minutes))
        )
    event: Resource = {
        "kind": "calendar#event",
        "id": planned.id,
        "status": "confirmed",
        "htmlLink": f"https://www.google.com/calendar/event?eid={planned.id}",
        "summary": planned.title,
        "start": start,
        "end": end,
        "organizer": _person(planned.organizer),
        "eventType": "default",
    }
    if planned.guests:
        event["attendees"] = [
            _person(email) | {"responseStatus": answer} for email, answer in planned.guests.items()
        ]
    if planned.where:
        event["location"] = planned.where
    if planned.notes:
        event["description"] = planned.notes
    if planned.repeats:
        event["recurrence"] = [f"RRULE:{planned.repeats}"]
    if planned.free:
        event["transparency"] = "transparent"
    return event


_CALENDARS: dict[str, Calendars] = {}


def calendars_of(user_id: str) -> Calendars:
    """Return the user's calendars, the committed agenda until a case changes them."""
    return _CALENDARS.setdefault(user_id, Calendars(_agenda()))


# --- Google's REST API ---------------------------------------------------------------------------


def _mentions(event: Resource, query: str) -> bool:
    """Whether every word of query is in the event, where Google's q looks for them."""
    people = [event.get("organizer") or {}, *cast("list[object]", event.get("attendees") or [])]
    named = [
        str(cast("Resource", person).get(key) or "")
        for person in people
        for key in ("displayName", "email")
    ]
    text = " ".join(
        [*(str(event.get(k) or "") for k in ("summary", "description", "location")), *named]
    )
    return all(word in text.lower() for word in query.lower().split())


def _instant(value: object, zone: ZoneInfo) -> datetime | None:
    if not value:
        return None
    try:
        at = isoparse(str(value).replace(" ", "T", 1))
    except ValueError as bad:
        raise AppError(message="Bad Request", status_code=400) from bad
    return at if at.tzinfo else at.replace(tzinfo=zone)


def _page(calendar: Calendar, query: Arguments) -> Reply:
    """Return Google's events.list page for a query in Google's own parameter names."""
    expanded = str(query.get("singleEvents")).lower() == "true"
    if query.get("orderBy") == "startTime" and not expanded:
        raise AppError(
            message="The requested ordering is not available for the particular query.",
            status_code=400,
        )
    listed = calendar.between if expanded else calendar.unexpanded
    found = [
        event
        for event in listed(
            _instant(query.get("timeMin"), calendar.zone),
            _instant(query.get("timeMax"), calendar.zone),
        )
        if _mentions(event, str(query.get("q") or ""))
    ]
    first = int(str(query.get("pageToken") or 0))
    last = first + int(str(query.get("maxResults") or _PAGE))
    page: Reply = {
        "kind": "calendar#events",
        "summary": calendar.name,
        "timeZone": str(calendar.zone),
        "accessRole": calendar.role,
        "items": found[first:last],
    }
    return page | {"nextPageToken": str(last)} if last < len(found) else page


def answer_rest(request: ProxyRequest) -> object:
    """Answer one Google Calendar REST request the way Composio's proxy hands it back."""
    mine = calendars_of(request.user_id)
    path = request.endpoint.partition("/calendar/v3/")[2]
    if path == "users/me/calendarList":
        return {"kind": "calendar#calendarList", "items": [each.entry() for each in mine.all]}
    named = re.fullmatch(r"calendars/([^/]+)/events(?:/([^/]+))?", path)
    if named is None:
        raise NotImplementedError(f"fake Calendar has no answer for {request.method} {path}")
    calendar, event_id = mine.named(unquote(named[1])), unquote(named[2] or "")
    body = cast("Resource", request.body or {})
    if request.method == "GET":
        return calendar.get(event_id) if event_id else _page(calendar, request.query or {})
    if request.method == "POST":
        return calendar.add(body)
    if request.method == "PATCH":
        return calendar.patch(event_id, body)
    if request.method == "PUT":
        return calendar.put(event_id, body)
    calendar.delete(event_id)
    return None


# --- The tools Composio hosts --------------------------------------------------------------------


def _text(arguments: Arguments, *keys: str) -> str:
    return next((str(arguments[key]) for key in keys if arguments.get(key)), "")


def _in(mine: Calendars, arguments: Arguments) -> Calendar:
    return mine.named(_text(arguments, "calendar_id", "calendarId") or PRIMARY)


def _busy(calendar: Calendar, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Return the times the calendar's owner is taken, as freeBusy does: declined and free ones aside."""
    taken: list[tuple[datetime, datetime]] = []
    for event in calendar.between(start, end):
        mine = [a for a in cast("list[Resource]", event.get("attendees") or []) if a.get("self")]
        declined = any(me.get("responseStatus") == "declined" for me in mine)
        if declined or event.get("transparency") == "transparent":
            continue
        begins, ends = calendar.moment(event["start"]), calendar.moment(event["end"])
        if taken and begins <= taken[-1][1]:
            taken[-1] = (taken[-1][0], max(ends, taken[-1][1]))
        else:
            taken.append((begins, ends))
    return taken


def _free_busy(mine: Calendars, arguments: Arguments, *, with_free: bool) -> Reply:
    """Answer the free/busy query; a naive time is read in the zone the call names, UTC by default."""
    zone = ZoneInfo(_text(arguments, "timezone", "timeZone") or "UTC")
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    start = _instant(_text(arguments, "time_min", "timeMin"), zone) or midnight
    end = _instant(_text(arguments, "time_max", "timeMax"), zone) or start + timedelta(days=1)
    names = [str(each["id"]) for each in _named_by("id", arguments.get("items") or [PRIMARY])]

    def spans(edges: Iterable[tuple[datetime, datetime]]) -> list[Reply]:
        return [
            {"start": a.astimezone(zone).isoformat(), "end": b.astimezone(zone).isoformat()}
            for a, b in edges
        ]

    answers: Reply = {}
    for name in names:
        try:
            calendar = mine.named(name)
        except AppError:
            answers[name] = {"errors": [{"domain": "global", "reason": "notFound"}], "busy": []}
            continue
        busy = _busy(calendar, start, end)
        edges = [start, *(edge for pair in busy for edge in pair), end]
        gaps = [(a, b) for a, b in zip(edges[::2], edges[1::2], strict=True) if a < b]
        answers[name] = {"busy": spans(busy)} | ({"free": spans(gaps)} if with_free else {})
    return {
        "kind": "calendar#freeBusy",
        "timeMin": start.astimezone(zone).isoformat(),
        "timeMax": end.astimezone(zone).isoformat(),
        "calendars": answers,
    }


def _list_events(mine: Calendars, arguments: Arguments) -> Reply:
    return _page(_in(mine, arguments), arguments)


def _find_event(mine: Calendars, arguments: Arguments) -> Reply:
    given = arguments | {
        "q": arguments.get("query"),
        "singleEvents": arguments.get("single_events") is not False,
        "orderBy": arguments.get("order_by"),
        "maxResults": arguments.get("max_results") or 10,
    }
    page = _page(_in(mine, arguments), given)
    return page | {"event_data": {"event_data": page["items"]}}


def _list_everywhere(mine: Calendars, arguments: Arguments) -> Reply:
    asked = cast("list[str] | None", arguments.get("calendar_ids"))
    queried = [mine.named(name) for name in asked] if asked else mine.all
    given = {
        "q": arguments.get("q"),
        "timeMin": arguments.get("time_min"),
        "timeMax": arguments.get("time_max"),
        "singleEvents": arguments.get("single_events") is not False,
        "maxResults": arguments.get("max_results_per_calendar"),
    }
    events = [
        {"source_calendar_id": calendar.id, "event": event}
        for calendar in queried
        for event in cast("list[Resource]", _page(calendar, given)["items"])
    ]
    return {"events": events, "calendars_queried": [calendar.id for calendar in queried]}


def _written_zone(arguments: Arguments) -> ZoneInfo:
    """Return the zone a hosted write reads a time in, which is UTC and not the calendar's when none is named."""
    return ZoneInfo(_text(arguments, "timezone") or "UTC")


def _written(arguments: Arguments) -> Resource:
    """Return the event a create or update call describes, its end told by a duration."""
    zone = _written_zone(arguments)
    given = _instant(arguments.get("start_datetime"), zone)
    if given is None:
        raise RefusalError("start_datetime is required")
    # The hosted tools strip an offset and read the bare clock in the named zone.
    start = given.replace(tzinfo=zone)
    minutes = arguments.get("event_duration_minutes")
    length = timedelta(
        hours=int(str(arguments.get("event_duration_hour") or 0)),
        minutes=int(str(30 if minutes is None else minutes)),
    )
    event: Resource = {
        "start": {"dateTime": start.isoformat(), "timeZone": str(zone)},
        "end": {"dateTime": (start + length).isoformat(), "timeZone": str(zone)},
    }
    for key in ("summary", "description", "location", "attendees", "recurrence"):
        if arguments.get(key) is not None:
            event[key] = arguments[key]
    return event


def _create_event(mine: Calendars, arguments: Arguments) -> Reply:
    event = _written(arguments)
    if not arguments.get("exclude_organizer"):
        guests = _named_by("email", event.get("attendees") or [])
        others = [guest for guest in guests if guest["email"] != MY_EMAIL]
        event["attendees"] = [*others, {"email": MY_EMAIL}]
    return {"response_data": _in(mine, arguments).add(event)}


#: What a replaced event keeps, since only Google writes it: one day of a series stays that day.
_GOOGLES_OWN = (
    "kind",
    "id",
    "status",
    "htmlLink",
    "organizer",
    "eventType",
    "recurringEventId",
    "originalStartTime",
)


def _update_event(mine: Calendars, arguments: Arguments) -> Reply:
    """Replace the event, as the hosted tool does: a field left out is gone."""
    calendar = _in(mine, arguments)
    before = calendar.get(_text(arguments, "event_id"))
    given = _written(arguments)
    if "attendees" in given:
        given["attendees"] = _guests(given["attendees"])
    kept = {k: before[k] for k in _GOOGLES_OWN if k in before}
    return {"response_data": calendar.put(str(before["id"]), kept | given)}


def _patch_event(mine: Calendars, arguments: Arguments) -> Reply:
    calendar = _in(mine, arguments)
    event_id = _text(arguments, "event_id")
    zone = _written_zone(arguments)
    changes: Resource = {
        key: arguments[key]
        for key in ("summary", "description", "location", "attendees")
        if arguments.get(key) is not None
    }
    for edge, key in (("start", "start_time"), ("end", "end_time")):
        given = _text(arguments, key)
        at = _instant(given, zone)
        if at is None:
            continue
        changes[edge] = (
            {"date": given, "dateTime": None, "timeZone": None}
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", given)
            else {"dateTime": at.isoformat(), "timeZone": str(zone), "date": None}
        )
    if answer := _text(arguments, "rsvp_response"):
        guests = cast("list[Resource]", calendar.get(event_id).get("attendees") or [])
        if not any(guest.get("self") for guest in guests):
            raise RefusalError("The user is not an attendee of this event.")
        changes["attendees"] = [
            guest | {"responseStatus": answer} if guest.get("self") else guest for guest in guests
        ]
    return calendar.patch(event_id, changes)


def _remove_attendee(mine: Calendars, arguments: Arguments) -> Reply:
    calendar, event_id = _in(mine, arguments), _text(arguments, "event_id")
    guests = cast("list[Resource]", calendar.get(event_id).get("attendees") or [])
    left = [guest for guest in guests if guest["email"] != _text(arguments, "attendee_email")]
    return {"event": calendar.patch(event_id, {"attendees": left})}


def _delete_event(mine: Calendars, arguments: Arguments) -> Reply:
    _in(mine, arguments).delete(_text(arguments, "event_id"))
    return {"response_data": {"status": "success"}}


_HOSTED: dict[str, Callable[[Calendars, Arguments], Reply]] = {
    "GOOGLECALENDAR_FIND_FREE_SLOTS": lambda mine, given: _free_busy(mine, given, with_free=True),
    "GOOGLECALENDAR_FREE_BUSY_QUERY": lambda mine, given: _free_busy(mine, given, with_free=False),
    "GOOGLECALENDAR_EVENTS_LIST": _list_events,
    "GOOGLECALENDAR_EVENTS_LIST_ALL_CALENDARS": _list_everywhere,
    "GOOGLECALENDAR_EVENTS_GET": lambda mine, given: _in(mine, given).get(_text(given, "event_id")),
    "GOOGLECALENDAR_FIND_EVENT": _find_event,
    "GOOGLECALENDAR_LIST_CALENDARS": lambda mine, _: {"calendars": [c.entry() for c in mine.all]},
    "GOOGLECALENDAR_CREATE_EVENT": _create_event,
    "GOOGLECALENDAR_PATCH_EVENT": _patch_event,
    "GOOGLECALENDAR_UPDATE_EVENT": _update_event,
    "GOOGLECALENDAR_DELETE_EVENT": _delete_event,
    "GOOGLECALENDAR_REMOVE_ATTENDEE": _remove_attendee,
}


# --- What a run left behind ----------------------------------------------------------------------


def _by_clock(calendar: Calendar, event: Resource) -> str:
    """Return when an event starts as a case writes it: the days from today and the wall clock."""
    start = calendar.moment(event["start"]).astimezone(calendar.zone)
    days = (start.date() - datetime.now(calendar.zone).date()).days
    return f"{days:+d} {start:%H:%M}"


def _by_weekday(calendar: Calendar, event: Resource) -> str:
    """Return an event's start by its weekday when that is within a week, else by its days from today."""
    start = calendar.moment(event["start"]).astimezone(calendar.zone)
    days = (start.date() - datetime.now(calendar.zone).date()).days
    return f"{start:%A %H:%M}" if 0 <= days <= 7 else _by_clock(calendar, event)


def _takes_place(mine: Calendars, title: str, day: int) -> bool:
    """Whether an event of that title is on any calendar so many days from today."""
    midnight = datetime.combine(
        datetime.now(mine.zone).date() + timedelta(days=day), time(), mine.zone
    )
    return any(
        title.lower() in str(event.get("summary") or "").lower()
        for calendar in mine.all
        for event in calendar.between(midnight, midnight + timedelta(days=1))
    )


def _days_between(calendar: Calendar, event: Resource) -> int | None:
    """Return how many days lie between an event's times over the next weeks; None when it varies or never repeats."""
    listed = calendar._instances(event, datetime.now(UTC) + timedelta(days=60))
    days = [calendar.moment(one["start"]).astimezone(calendar.zone).date() for one in listed]
    gaps = {(after - before).days for before, after in pairwise(days)}
    return gaps.pop() if len(gaps) == 1 else None


def project_events(user_id: str, wanted: Iterable[object]) -> list[dict[str, object]]:
    """Return, for each expected event, what the calendars hold under that title.

    An entry names an event by title and any of: count, starts ("+1 17:30", days from today and the
    user's clock), within_a_week ("Tuesday 07:00", the same start by its weekday), minutes, guests
    (each one's email and answer), invited (everyone on it but the user), repeats (a part of its
    rule), every_days (how many days lie between two of its times, when that never changes), days
    (whether it takes place so many days from today).
    """
    mine = calendars_of(user_id)
    held = [(calendar, event) for calendar in mine.all for event in calendar.events.values()]
    held += [
        (calendar, event)
        for calendar in mine.all
        for event in calendar.changed.values()
        if event is not None
    ]
    entries: list[dict[str, object]] = []
    for want in wanted:
        entry = cast("dict[str, object]", want)
        title = str(entry["title"])
        found = [(c, e) for c, e in held if title.lower() in str(e.get("summary") or "").lower()]
        got: dict[str, object] = {"title": title}
        if "count" in entry:
            got["count"] = len(found)
        calendar, event = found[-1] if found else (mine.all[0], None)
        if "starts" in entry:
            got["starts"] = _by_clock(calendar, event) if event else None
        if "within_a_week" in entry:
            got["within_a_week"] = _by_weekday(calendar, event) if event else None
        if "days" in entry:
            asked = cast("dict[int, bool]", entry["days"])
            got["days"] = {day: _takes_place(mine, title, day) for day in asked}
        if "minutes" in entry:
            length = (
                calendar.moment(event["end"]) - calendar.moment(event["start"]) if event else None
            )
            got["minutes"] = length and int(length.total_seconds() // 60)
        guests = cast("list[Resource]", (event or {}).get("attendees") or [])
        if "guests" in entry:
            got["guests"] = {str(guest["email"]): guest["responseStatus"] for guest in guests}
        if "invited" in entry:
            got["invited"] = [guest["email"] for guest in guests if guest["email"] != MY_EMAIL]
        if "repeats" in entry:
            rules = " ".join(cast("list[str]", (event or {}).get("recurrence") or []))
            got["repeats"] = entry["repeats"] if str(entry["repeats"]) in rules else rules
        if "every_days" in entry:
            got["every_days"] = _days_between(calendar, event) if event else None
        entries.append(got)
    return entries


# --- The app --------------------------------------------------------------------------------------


def _register_own(client: ComposioClient) -> object:
    from app.agents.tools.integrations.calendar_tool import register_calendar_custom_tools

    return register_calendar_custom_tools(client)


def _on_calendars(answer: Callable[[Calendars, Arguments], Reply]) -> Handler:
    def answered(user_id: str, arguments: Arguments) -> Reply:
        try:
            return answer(calendars_of(user_id), arguments)
        except AppError as refused:
            raise RefusalError(refused.message) from refused

    return answered


CALENDAR = FakeApp(
    "googlecalendar",
    hosted={name: _on_calendars(answer) for name, answer in _HOSTED.items()},
    schemas=CALENDAR_DIR / "calendar_tools.json",
    register_own=_register_own,
)


async def _proxied(request: ProxyRequest) -> object:
    return answer_rest(request)


def _from_app(name: str, arguments: Arguments, user_id: str) -> object:
    return CALENDAR.call(user_id, name, arguments)["data"]


def stand_in() -> FakeApp:
    """Put the calendars behind GAIA's own calendar calls, for the life of the process."""
    from app.agents.tools.integrations import calendar_tool
    from app.services import calendar_service

    patch.object(calendar_service, "proxy_request", _proxied).start()
    patch.object(calendar_tool, "proxy_request_sync", answer_rest).start()
    patch.object(calendar_tool, "execute_tool", _from_app).start()
    return CALENDAR
