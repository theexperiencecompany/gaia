"""File what the agent read out of a mail onto the calendar: add, propose, change or cancel.

The agent owns understanding the mail and passes the fields it read; this module owns
everything deterministic about acting on them: date/time validation and normalization,
the past/unpaid filter, the user's auto-add policy, dedupe by proposal reference, the
free-slot check, calendar writes, the per-event todo spawn, and .ics invite parsing.
"""

from base64 import urlsafe_b64decode
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from app.constants.calendar import BookingIntent, BookingKind
from app.constants.todos import WAITING_FOR_APPROVAL_LABEL, TodoCompleter
from app.db.repositories.calendar import calendar_repository
from app.db.repositories.todos import todo_repository
from app.decorators.entitlements import is_paid
from app.models.calendar_models import (
    CalendarBookingInput,
    EventCreateRequest,
    EventDeleteRequest,
    EventUpdateRequest,
    GoogleCalendarEventResource,
)
from app.models.composio_schemas.gmail import GmailMessagePart
from app.models.integrations.gmail_messages import RelayedGmailMessage
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoUpdate
from app.services.analytics_service import capture
from app.services.calendar.ics import parse_ics
from app.services.calendar.spawn import spawn_event_todo
from app.services.calendar_service import (
    create_calendar_event,
    delete_calendar_event,
    fetch_all_calendar_events,
    get_calendar_event,
    search_calendar_events_native,
    update_calendar_event,
)
from app.services.canvas_markdown import with_section_appended
from app.services.composio.custom_tools.gmail_constants import GMAIL_API_BASE
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.todos.errors import ExternalRefTakenError
from app.services.tracked_todo_service import CANVAS_TEMPLATE, tracked_todo_service
from app.utils.errors import IntegrationNotConnectedError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.calendars import CalendarEventConfirmed, CalendarEventProposed
from shared.py.analytics.client import Dedupe
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.wide_events import log

_CHANGE_WINDOW = timedelta(days=90)
_PROPOSAL_SECTION = "Proposed event"
_KIND_RE = re.compile(r"^- Kind: (.+)$", re.MULTILINE)
_SUMMARY_RE = re.compile(r"^- Summary: (.+)$", re.MULTILINE)
_START_RE = re.compile(r"^- Start: (.+)$", re.MULTILINE)
_END_RE = re.compile(r"^- End: (.*)$", re.MULTILINE)
_ALL_DAY_RE = re.compile(r"^- All day: (.+)$", re.MULTILINE)
_LOCATION_RE = re.compile(r"^- Location: (.*)$", re.MULTILINE)
_ORGANIZER_RE = re.compile(r"^- Organizer: (.*)$", re.MULTILINE)
_REF_RE = re.compile(r"^- Confirmation ref: (.*)$", re.MULTILINE)
_SOURCE_RE = re.compile(r"^- Source: (.+)$", re.MULTILINE)

_DEFAULT_TIMED_DURATION = timedelta(hours=1)


class MailIngestOutcome(StrEnum):
    AUTO_ADDED = "auto_added"
    PROPOSED = "proposed"
    EXISTS = "exists"
    UPDATED = "updated"
    DELETED = "deleted"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class BookingOutcome:
    """What filing one calendar item did; reason says why it was skipped, when it was."""

    outcome: MailIngestOutcome
    todo_id: str | None = None
    event_id: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ProposalConfirmOutcome:
    todo_id: str
    confirmed: bool = False
    event_id: str | None = None
    reason: str = "not_found"


@dataclass(frozen=True)
class _Times:
    start: datetime
    end: datetime
    all_day: bool


def _parse_when(
    raw: str | None, *, timezone_name: str | None, field: str
) -> tuple[datetime | None, bool]:
    """Parse one ISO datetime (with offset, or a timezone name) or date; return it and whether it was date-only."""
    if raw is None or not raw.strip():
        return None, False
    text = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            day = date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"{field} is not a valid date: {raw!r}") from exc
        return datetime.combine(day, time.min, tzinfo=UTC), True
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"{field} must be ISO 8601 (2026-03-02T09:30:00+05:30) or a date (2026-03-02)"
        ) from exc
    if parsed.tzinfo is None:
        if not timezone_name:
            raise ValueError(
                f"{field} has no offset: pass an ISO datetime with an offset or a timezone"
            )
        try:
            parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {timezone_name!r}") from exc
    return parsed, False


def _resolve_times(booking: CalendarBookingInput, *, require_start: bool) -> _Times | None:
    """Return the event's normalized start, end and all-day flag; None when no start was given."""
    start, start_is_date = _parse_when(booking.start, timezone_name=booking.timezone, field="start")
    end, end_is_date = _parse_when(booking.end, timezone_name=booking.timezone, field="end")
    if start is None:
        if require_start:
            raise ValueError(
                "start is required: pass the event's date or datetime as the mail gives it"
            )
        return None
    all_day = booking.all_day or start_is_date or end_is_date
    if all_day:
        start = datetime.combine(start.date(), time.min, tzinfo=UTC)
        end_day = (end or start).date()
        end = datetime.combine(
            end_day if end_day > start.date() else start.date() + timedelta(days=1),
            time.min,
            tzinfo=UTC,
        )
        return _Times(start=start, end=end, all_day=True)
    end = end or start + _DEFAULT_TIMED_DURATION
    if end <= start:
        raise ValueError("end must be after start")
    return _Times(start=start, end=end, all_day=False)


async def file_calendar_booking(
    user_id: str, booking: CalendarBookingInput, *, now: datetime | None = None
) -> BookingOutcome:
    """Apply the calendar policy to one item the agent read: add it, propose it, change it or cancel it."""
    at = now or datetime.now(UTC)
    if booking.intent in (BookingIntent.CHANGE, BookingIntent.CANCEL):
        return await _apply_change_or_cancel(user_id, booking, at)
    times = _resolve_times(booking, require_start=True)
    if times is None:
        return BookingOutcome(MailIngestOutcome.SKIPPED, reason="no_start")
    if times.start < at:
        return BookingOutcome(MailIngestOutcome.SKIPPED, reason="past")
    if not await is_paid(user_id):
        return BookingOutcome(MailIngestOutcome.SKIPPED, reason="unpaid")
    prefs = await calendar_repository.get_for_user(user_id)
    auto_add = prefs.auto_add_provider_bookings if prefs is not None else True
    provider_confirmed = booking.provider_confirmed and booking.kind is not BookingKind.MEETING
    if provider_confirmed and auto_add:
        outcome = await _auto_add(user_id, booking, times)
    else:
        outcome = await _propose(user_id, booking, times)
    log.set(
        mail_booking={
            "outcome": outcome.outcome.value,
            "kind": booking.kind.value,
            "reason": outcome.reason,
            "todo_id": outcome.todo_id,
            "event_id": outcome.event_id,
        }
    )
    return outcome


async def _auto_add(user_id: str, booking: CalendarBookingInput, times: _Times) -> BookingOutcome:
    try:
        created = await create_calendar_event(
            _create_request(booking, times, attendees=None), user_id
        )
    except IntegrationNotConnectedError:
        log.warning("calendar.mail_no_calendar", user_id=user_id)
        return BookingOutcome(MailIngestOutcome.SKIPPED, reason="no_calendar")
    if created.id is None:
        raise RuntimeError("calendar create from mail returned no event id")
    event = await get_calendar_event("primary", created.id, user_id)
    if event is None:
        created.calendarId = "primary"
        event = created
    spawned = await spawn_event_todo(user_id, event)
    return BookingOutcome(
        MailIngestOutcome.AUTO_ADDED,
        todo_id=spawned.todo_id,
        event_id=created.id,
        reason=None if spawned.spawned else spawned.reason.value,
    )


async def _propose(
    user_id: str,
    booking: CalendarBookingInput,
    times: _Times,
) -> BookingOutcome:
    ref = ExternalRef(
        source=ExternalRefSource.CALENDAR_PROPOSAL,
        id=f"{_mail_key(booking)}:{times.start.isoformat()}",
    )
    conflict = await _slot_conflict(user_id, times)
    canvas = with_section_appended(
        CANVAS_TEMPLATE.format(title=booking.summary),
        _PROPOSAL_SECTION,
        _proposal_facts(booking, times, conflict),
    )
    try:
        creation = await tracked_todo_service.create_tracked_todo(
            user_id,
            booking.summary,
            description=f"Proposed calendar event from mail: {booking.summary}",
            labels=["calendar-event", WAITING_FOR_APPROVAL_LABEL],
            initial_canvas=canvas,
            external_ref=ref,
            schedule=TodoUpdate(due_date=times.start),
            done_when=(
                "The proposal is confirmed and the event created",
                "The proposal is dismissed",
            ),
        )
    except ExternalRefTakenError:
        return BookingOutcome(MailIngestOutcome.EXISTS, reason="already_proposed")
    with analytics_context(worker_context(Trigger.INTEGRATION_TRIGGER)):
        capture(
            UserId(user_id),
            CalendarEventProposed(event_kind=booking.kind.value, source=booking.source),
            dedupe=Dedupe(key=ref.id, occurred_at=times.start),
        )
    return BookingOutcome(MailIngestOutcome.PROPOSED, todo_id=creation.todo.id, reason=None)


async def import_ics_from_mail(
    user_id: str, message_id: str, *, now: datetime | None = None
) -> list[BookingOutcome]:
    """Read a mail's .ics invite attachment and propose each live VEVENT in it."""
    at = now or datetime.now(UTC)
    texts = await _fetch_ics_texts(user_id, message_id)
    outcomes: list[BookingOutcome] = []
    for text in texts:
        for event in parse_ics(text):
            if event.cancelled or event.start is None:
                continue
            booking = CalendarBookingInput(
                intent=BookingIntent.CREATE,
                kind=BookingKind.ICS_EVENT,
                summary=event.summary,
                start=event.start.isoformat(),
                end=event.end.isoformat() if event.end is not None else None,
                all_day=event.all_day,
                location=event.location,
                organizer_email=event.organizer_email,
                confirmation_ref=event.uid,
                provider_confirmed=False,
                thread_id=event.uid,
                message_id=message_id,
                source="ics",
            )
            times = _resolve_times(booking, require_start=True)
            if times is None or times.start < at:
                outcomes.append(BookingOutcome(MailIngestOutcome.SKIPPED, reason="past"))
                continue
            if not await is_paid(user_id):
                outcomes.append(BookingOutcome(MailIngestOutcome.SKIPPED, reason="unpaid"))
                continue
            outcomes.append(await _propose(user_id, booking, times))
    return outcomes


async def _fetch_ics_texts(user_id: str, message_id: str) -> list[str]:
    response = await proxy_request(
        ProxyRequest(
            user_id=user_id,
            toolkit="GMAIL",
            endpoint=f"{GMAIL_API_BASE}/users/me/messages/{message_id}",
            method="GET",
            query={"format": "full"},
        )
    )
    message = RelayedGmailMessage.model_validate(response)
    texts: list[str] = []
    if message.payload is not None:
        _collect_ics_parts(message.payload, texts)
    return texts


def _collect_ics_parts(part: GmailMessagePart, texts: list[str]) -> None:
    mime_type = (part.mime_type or "").lower()
    filename = (part.filename or "").lower()
    if (
        part.body is not None
        and part.body.data
        and (mime_type == "text/calendar" or filename.endswith(".ics"))
    ):
        encoded = part.body.data
        padded = encoded + "=" * (-len(encoded) % 4)
        texts.append(urlsafe_b64decode(padded.encode()).decode("utf-8", errors="replace"))
    for child in part.parts:
        _collect_ics_parts(child, texts)


async def _slot_conflict(user_id: str, times: _Times) -> str | None:
    prefs = await calendar_repository.get_for_user(user_id)
    calendars = (
        prefs.selected_calendars if prefs is not None and prefs.selected_calendars else ["primary"]
    )
    for calendar_id in calendars:
        try:
            fetched = await fetch_all_calendar_events(
                calendar_id,
                user_id,
                time_min=times.start.isoformat(),
                time_max=times.end.isoformat(),
            )
        except Exception as exc:
            log.warning(
                "calendar.mail_slot_check_failed",
                user_id=user_id,
                error_type=type(exc).__name__,
            )
            return "slot check failed"
        for other in fetched.items:
            if _overlaps(other, times.start, times.end):
                return other.summary or "another event"
    return None


def _overlaps(other: GoogleCalendarEventResource, start: datetime, end: datetime) -> bool:
    other_start = _when(other.start.dateTime if other.start else None)
    other_end = _when(other.end.dateTime if other.end else None) if other.end else None
    if other_start is None:
        return False
    return other_start < end and start < (other_end or other_start)


def _when(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


async def _apply_change_or_cancel(
    user_id: str, booking: CalendarBookingInput, at: datetime
) -> BookingOutcome:
    if booking.intent is BookingIntent.CANCEL:
        return await _apply_cancel(user_id, booking, at)
    return await _apply_change(user_id, booking, at)


async def _find_booked_event(
    user_id: str, booking: CalendarBookingInput, at: datetime
) -> GoogleCalendarEventResource | None:
    ref = booking.confirmation_ref
    if not ref:
        return None
    try:
        result = await search_calendar_events_native(
            ref,
            user_id,
            time_min=at.isoformat(),
            time_max=(at + _CHANGE_WINDOW).isoformat(),
        )
    except IntegrationNotConnectedError:
        log.warning("calendar.mail_no_calendar", user_id=user_id)
        return None
    for event in result.matching_events:
        if ref in (event.description or ""):
            return event
    return None


async def _apply_cancel(
    user_id: str, booking: CalendarBookingInput, at: datetime
) -> BookingOutcome:
    if not booking.confirmation_ref:
        return BookingOutcome(MailIngestOutcome.SKIPPED, reason="missing_confirmation_ref")
    event = await _find_booked_event(user_id, booking, at)
    if event is None or event.id is None:
        return BookingOutcome(MailIngestOutcome.SKIPPED, reason="cancel_unmatched")
    await delete_calendar_event(
        EventDeleteRequest(event_id=event.id, calendar_id=event.calendarId or "primary"),
        user_id,
    )
    return BookingOutcome(MailIngestOutcome.DELETED, event_id=event.id)


async def _apply_change(
    user_id: str, booking: CalendarBookingInput, at: datetime
) -> BookingOutcome:
    if not booking.confirmation_ref:
        return BookingOutcome(MailIngestOutcome.SKIPPED, reason="missing_confirmation_ref")
    event = await _find_booked_event(user_id, booking, at)
    if event is None or event.id is None:
        return BookingOutcome(MailIngestOutcome.SKIPPED, reason="change_unmatched")
    times = _resolve_times(booking, require_start=False)
    await update_calendar_event(
        EventUpdateRequest(
            event_id=event.id,
            calendar_id=event.calendarId or "primary",
            summary=booking.summary,
            start=times.start.isoformat() if times is not None else None,
            end=times.end.isoformat() if times is not None else None,
            is_all_day=times.all_day if times is not None else None,
            location=booking.location,
        ),
        user_id,
    )
    return BookingOutcome(MailIngestOutcome.UPDATED, event_id=event.id)


def _create_request(
    booking: CalendarBookingInput, times: _Times, *, attendees: list[str] | None
) -> EventCreateRequest:
    if times.all_day:
        start_text = times.start.date().isoformat()
        end_text = times.end.date().isoformat()
    else:
        start_text = times.start.isoformat()
        end_text = times.end.isoformat()
    return EventCreateRequest(
        summary=booking.summary,
        description=_booking_description(booking),
        location=booking.location,
        is_all_day=times.all_day,
        start=start_text,
        end=end_text,
        timezone=booking.timezone,
        attendees=attendees,
    )


def _booking_description(booking: CalendarBookingInput) -> str:
    parts = [f"Added from mail ({booking.source})"]
    if booking.organizer_email:
        parts.append(f"from {booking.organizer_email}")
    if booking.confirmation_ref:
        parts.append(f"confirmation {booking.confirmation_ref}")
    return " · ".join(parts)


def _mail_key(booking: CalendarBookingInput) -> str:
    return booking.thread_id or booking.message_id or booking.confirmation_ref or booking.summary


def _one_line(value: str | None) -> str:
    return " ".join((value or "").split())


def _proposal_facts(booking: CalendarBookingInput, times: _Times, conflict: str | None) -> str:
    lines = [
        f"- Kind: {booking.kind.value}",
        f"- Summary: {_one_line(booking.summary)}",
        f"- Start: {times.start.isoformat()}",
        f"- End: {times.end.isoformat()}",
        f"- All day: {'yes' if times.all_day else 'no'}",
        f"- Location: {_one_line(booking.location)}",
        f"- Organizer: {booking.organizer_email or ''}",
        f"- Confirmation ref: {booking.confirmation_ref or ''}",
        f"- Source: {booking.source}",
        f"- Slot: {conflict or 'free'}",
        "- To add this event, confirm this proposal.",
    ]
    return "\n".join(lines)


def _fact(regex: re.Pattern[str], canvas: str | None) -> str | None:
    if not canvas:
        return None
    match = regex.search(canvas)
    return match.group(1).strip() if match else None


def _booking_from_canvas(
    canvas: str | None,
) -> tuple[CalendarBookingInput, _Times] | None:
    start_text = _fact(_START_RE, canvas)
    summary = _fact(_SUMMARY_RE, canvas)
    kind_text = _fact(_KIND_RE, canvas)
    if not start_text or not summary or not kind_text:
        return None
    try:
        booking = CalendarBookingInput(
            intent=BookingIntent.CREATE,
            kind=BookingKind(kind_text),
            summary=summary,
            start=start_text,
            end=_fact(_END_RE, canvas) or None,
            all_day=(_fact(_ALL_DAY_RE, canvas) or "no").lower() == "yes",
            location=_fact(_LOCATION_RE, canvas) or None,
            organizer_email=_fact(_ORGANIZER_RE, canvas) or None,
            confirmation_ref=_fact(_REF_RE, canvas) or None,
            source="ics" if _fact(_SOURCE_RE, canvas) == "ics" else "gmail",
        )
        times = _resolve_times(booking, require_start=True)
    except (ValueError, ValidationError):
        return None
    if times is None:
        return None
    return booking, times


async def confirm_proposal(
    user_id: str, todo_id: str, *, now: datetime | None = None
) -> ProposalConfirmOutcome:
    """Create the event a proposal todo names, spawn its todo, and complete the proposal."""
    del now  # confirmation time does not change the proposed start
    doc = await todo_repository.get(todo_id, user_id=user_id)
    if doc is None:
        return ProposalConfirmOutcome(todo_id=todo_id, reason="not_found")
    ref = doc.external_ref
    if ref is None or ref.source is not ExternalRefSource.CALENDAR_PROPOSAL:
        return ProposalConfirmOutcome(todo_id=todo_id, reason="not_a_proposal")
    if doc.completed:
        return ProposalConfirmOutcome(todo_id=todo_id, reason="already_completed")
    parsed = _booking_from_canvas(doc.canvas_content)
    if parsed is None:
        return ProposalConfirmOutcome(todo_id=todo_id, reason="invalid_proposal")
    booking, times = parsed
    if not await is_paid(user_id):
        return ProposalConfirmOutcome(todo_id=todo_id, reason="unpaid")
    attendees = [booking.organizer_email] if booking.organizer_email else None
    created = await create_calendar_event(
        _create_request(booking, times, attendees=attendees), user_id
    )
    if created.id is None:
        raise RuntimeError("calendar create from proposal returned no event id")
    event = await get_calendar_event("primary", created.id, user_id)
    if event is None:
        created.calendarId = "primary"
        event = created
    await spawn_event_todo(user_id, event)
    await tracked_todo_service.complete_tracked_todo(
        todo_id,
        user_id,
        "Confirmed: calendar event created from the mail proposal.",
        by=TodoCompleter.USER,
    )
    with analytics_context(worker_context(Trigger.INTEGRATION_TRIGGER)):
        capture(
            UserId(user_id),
            CalendarEventConfirmed(event_kind=booking.kind.value, source=booking.source),
            dedupe=Dedupe(key=ref.id, occurred_at=times.start),
        )
    log.set(
        mail_booking={
            "proposal_confirmed": todo_id,
            "event_id": created.id,
            "kind": booking.kind.value,
        }
    )
    return ProposalConfirmOutcome(
        todo_id=todo_id, confirmed=True, event_id=created.id, reason="confirmed"
    )
