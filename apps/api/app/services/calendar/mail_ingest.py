"""Gmail realtime path into the calendar spine: bookings become events or proposals.

Provider-confirmed own bookings are added (and spawned) without asking when
the user's policy allows; anything a person sent, and every .ics invite, becomes
a proposed-event todo the user confirms. Change/cancel mail mutates the event
its confirmation ref names. The Inbox desk tool calls the same entry point, so
realtime mail and the daily backstop share one policy owner.
"""

from base64 import urlsafe_b64decode
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
import re

from pydantic import BaseModel, ConfigDict, Field

from app.constants.desk_buckets import DeskBucket
from app.constants.todos import WAITING_FOR_APPROVAL_LABEL, TodoCompleter
from app.db.repositories.calendar import calendar_repository
from app.db.repositories.todos import todo_repository
from app.decorators.entitlements import is_paid
from app.models.calendar_models import (
    EventCreateRequest,
    EventDeleteRequest,
    EventUpdateRequest,
    GoogleCalendarEventResource,
)
from app.models.composio_schemas.gmail import GmailMessagePart, GmailNewMessagePayload
from app.models.integrations.gmail_messages import RelayedGmailMessage
from app.models.todo_models import ExternalRef, ExternalRefSource
from app.services.analytics_service import capture
from app.services.calendar.mail_extract import (
    BookingKind,
    ExtractedBooking,
    booking_from_ics,
    extract_booking,
    parse_ics,
)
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
from app.services.composio.custom_tools.gmail_constants import GMAIL_API_BASE, GMAIL_SENT_LABEL
from app.services.composio.proxy_client import ProxyRequest, proxy_request
from app.services.mail.email_verdict import email_verdict
from app.services.todos.errors import ExternalRefTakenError
from app.services.tracked_todo_service import CANVAS_TEMPLATE, tracked_todo_service
from app.services.triggers.gmail_signals import gmail_gate_view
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


class MailIngestOutcome(StrEnum):
    AUTO_ADDED = "auto_added"
    PROPOSED = "proposed"
    EXISTS = "exists"
    UPDATED = "updated"
    DELETED = "deleted"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class ProposalConfirmOutcome:
    todo_id: str
    confirmed: bool = False
    event_id: str | None = None
    reason: str = "not_found"


@dataclass(frozen=True)
class _MailFacts:
    user_id: str
    payload: GmailNewMessagePayload
    data: Mapping[str, object]
    at: datetime
    ics_texts: list[str] | None = None


async def ingest_booking_mail(
    user_id: str,
    data: Mapping[str, object],
    *,
    now: datetime | None = None,
    ics_texts: list[str] | None = None,
) -> MailIngestOutcome:
    """Run one incoming mail through extraction and the booking policy. Returns what happened."""
    at = now or datetime.now(UTC)
    try:
        payload = GmailNewMessagePayload.model_validate(data)
    except Exception as exc:
        log.warning("calendar.mail_invalid_payload", user_id=user_id, error_type=type(exc).__name__)
        return MailIngestOutcome.SKIPPED
    if GMAIL_SENT_LABEL in (payload.label_ids or []):
        return MailIngestOutcome.SKIPPED
    facts = _MailFacts(user_id=user_id, payload=payload, data=data, at=at, ics_texts=ics_texts)
    bookings = await _bookings_from_mail(facts)
    outcome = MailIngestOutcome.SKIPPED
    seen_refs: set[str] = set()
    for booking in bookings:
        ref_key = booking.confirmation_ref or booking.summary
        if ref_key in seen_refs:
            continue
        seen_refs.add(ref_key)
        result = await _ingest_one(facts, booking)
        if result is not MailIngestOutcome.SKIPPED:
            outcome = result
            break
    log.set(
        mail_ingest={
            "outcome": outcome.value,
            "bookings": len(bookings),
            "kinds": [booking.kind.value for booking in bookings],
        }
    )
    return outcome


async def _bookings_from_mail(facts: _MailFacts) -> list[ExtractedBooking]:
    payload = facts.payload
    bookings: list[ExtractedBooking] = []
    if facts.ics_texts is not None or _indicates_ics(payload):
        bookings.extend(await _bookings_from_ics(facts))
    mail_booking = extract_booking(
        sender=payload.sender or "",
        subject=payload.subject or "",
        body=payload.message_text or "",
        now=facts.at,
    )
    if mail_booking is not None:
        bookings.append(mail_booking)
    return bookings


class _AttachmentMeta(BaseModel):
    """The two attachment facts the trigger payload may carry; anything else is ignored."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    filename: str | None = None
    mime_type: str | None = Field(default=None, alias="mimeType")


def _indicates_ics(payload: GmailNewMessagePayload) -> bool:
    for item in payload.attachment_list or []:
        if not isinstance(item, Mapping):
            continue
        meta = _AttachmentMeta.model_validate(item)
        if (meta.filename or "").lower().endswith(".ics"):
            return True
        if meta.mime_type == "text/calendar":
            return True
    return False


async def _bookings_from_ics(facts: _MailFacts) -> list[ExtractedBooking]:
    if facts.ics_texts is not None:
        texts = facts.ics_texts
    else:
        message_id = facts.payload.id or facts.payload.message_id
        if not message_id:
            return []
        try:
            texts = await _fetch_ics_texts(facts.user_id, message_id)
        except Exception as exc:
            log.error(
                "calendar.mail_ics_fetch_failed",
                user_id=facts.user_id,
                message_id=message_id,
                error_type=type(exc).__name__,
                exc_info=True,
            )
            return []
    bookings: list[ExtractedBooking] = []
    for text in texts:
        for event in parse_ics(text):
            if event.cancelled:
                continue
            bookings.append(booking_from_ics(event))
    return bookings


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


async def _ingest_one(facts: _MailFacts, booking: ExtractedBooking) -> MailIngestOutcome:
    if booking.kind is BookingKind.BOOKING_CANCELLED:
        return await _apply_cancel(facts, booking)
    if booking.kind is BookingKind.BOOKING_CHANGE:
        return await _apply_change(facts, booking)
    if booking.start is None or booking.start < facts.at:
        log.set(mail_ingest={"skipped": "past_or_timeless", "kind": booking.kind.value})
        return MailIngestOutcome.SKIPPED
    if not await is_paid(facts.user_id):
        log.set(mail_ingest={"skipped": "unpaid", "kind": booking.kind.value})
        return MailIngestOutcome.SKIPPED
    prefs = await calendar_repository.get_for_user(facts.user_id)
    auto_add = prefs.auto_add_provider_bookings if prefs is not None else True
    if booking.provider_confirmed and auto_add:
        return await _auto_add(facts, booking)
    return await _propose(facts, booking)


async def _auto_add(facts: _MailFacts, booking: ExtractedBooking) -> MailIngestOutcome:
    request = _create_request(booking, attendees=None)
    try:
        created = await create_calendar_event(request, facts.user_id)
    except IntegrationNotConnectedError:
        log.warning("calendar.mail_no_calendar", user_id=facts.user_id)
        return MailIngestOutcome.SKIPPED
    if created.id is None:
        raise RuntimeError("calendar create from mail returned no event id")
    event = await get_calendar_event("primary", created.id, facts.user_id)
    if event is None:
        created.calendarId = "primary"
        event = created
    outcome = await spawn_event_todo(facts.user_id, event)
    log.set(
        mail_ingest={
            "event_id": created.id,
            "spawn_reason": outcome.reason.value,
            "kind": booking.kind.value,
        }
    )
    return MailIngestOutcome.AUTO_ADDED


async def _propose(facts: _MailFacts, booking: ExtractedBooking) -> MailIngestOutcome:
    assert booking.start is not None  # _ingest_one refused timeless bookings
    needs_verdict = booking.is_person_sent or booking.source == "ics"
    if needs_verdict and not await _verdict_allows(facts):
        return MailIngestOutcome.SKIPPED
    message_key = _message_key(facts.payload)
    ref = ExternalRef(
        source=ExternalRefSource.CALENDAR_PROPOSAL,
        id=f"{message_key}:{booking.start.isoformat()}",
    )
    conflict = await _slot_conflict(facts, booking)
    canvas = with_section_appended(
        CANVAS_TEMPLATE.format(title=booking.summary),
        _PROPOSAL_SECTION,
        _proposal_facts(booking, conflict),
    )
    try:
        await tracked_todo_service.create_tracked_todo(
            facts.user_id,
            booking.summary,
            description=f"Proposed calendar event from mail: {booking.summary}",
            labels=["calendar-event", WAITING_FOR_APPROVAL_LABEL],
            initial_canvas=canvas,
            external_ref=ref,
            done_when=(
                "The proposal is confirmed and the event created",
                "The proposal is dismissed",
            ),
        )
    except ExternalRefTakenError:
        return MailIngestOutcome.EXISTS
    with analytics_context(worker_context(Trigger.INTEGRATION_TRIGGER)):
        capture(
            UserId(facts.user_id),
            CalendarEventProposed(event_kind=booking.kind.value, source=booking.source),
            dedupe=Dedupe(key=ref.id, occurred_at=booking.start),
        )
    return MailIngestOutcome.PROPOSED


async def _verdict_allows(facts: _MailFacts) -> bool:
    view = gmail_gate_view(facts.data)
    email_view: Mapping[str, object] = (
        view.as_email()
        if view is not None
        else {
            "from": {"address": facts.payload.sender or ""},
            "subject": facts.payload.subject or "",
            "snippet": (facts.payload.message_text or "")[:500],
        }
    )
    try:
        verdict = await email_verdict(
            facts.user_id,
            facts.payload.id or facts.payload.message_id,
            email_view,
            thread=None,
        )
    except Exception as exc:
        log.warning(
            "calendar.mail_verdict_failed",
            user_id=facts.user_id,
            error_type=type(exc).__name__,
        )
        return False
    return verdict.bucket in (DeskBucket.REPLY, DeskBucket.ACT)


async def _slot_conflict(facts: _MailFacts, booking: ExtractedBooking) -> str | None:
    assert booking.start is not None
    end = booking.end or booking.start + timedelta(hours=1)
    prefs = await calendar_repository.get_for_user(facts.user_id)
    calendars = (
        prefs.selected_calendars if prefs is not None and prefs.selected_calendars else ["primary"]
    )
    for calendar_id in calendars:
        try:
            fetched = await fetch_all_calendar_events(
                calendar_id,
                facts.user_id,
                time_min=booking.start.isoformat(),
                time_max=end.isoformat(),
            )
        except Exception as exc:
            log.warning(
                "calendar.mail_slot_check_failed",
                user_id=facts.user_id,
                error_type=type(exc).__name__,
            )
            return "slot check failed"
        for other in fetched.items:
            if _overlaps(other, booking.start, end):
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


async def _find_booked_event(
    facts: _MailFacts, booking: ExtractedBooking
) -> GoogleCalendarEventResource | None:
    ref = booking.confirmation_ref
    if not ref:
        return None
    try:
        result = await search_calendar_events_native(
            ref,
            facts.user_id,
            time_min=facts.at.isoformat(),
            time_max=(facts.at + _CHANGE_WINDOW).isoformat(),
        )
    except IntegrationNotConnectedError:
        log.warning("calendar.mail_no_calendar", user_id=facts.user_id)
        return None
    for event in result.matching_events:
        if ref in (event.description or ""):
            return event
    return None


async def _apply_cancel(facts: _MailFacts, booking: ExtractedBooking) -> MailIngestOutcome:
    event = await _find_booked_event(facts, booking)
    if event is None or event.id is None:
        log.set(mail_ingest={"skipped": "cancel_unmatched", "ref": booking.confirmation_ref})
        return MailIngestOutcome.SKIPPED
    await delete_calendar_event(
        EventDeleteRequest(event_id=event.id, calendar_id=event.calendarId or "primary"),
        facts.user_id,
    )
    return MailIngestOutcome.DELETED


async def _apply_change(facts: _MailFacts, booking: ExtractedBooking) -> MailIngestOutcome:
    if booking.start is None:
        return MailIngestOutcome.SKIPPED
    event = await _find_booked_event(facts, booking)
    if event is None or event.id is None:
        log.set(mail_ingest={"skipped": "change_unmatched", "ref": booking.confirmation_ref})
        return MailIngestOutcome.SKIPPED
    await update_calendar_event(
        EventUpdateRequest(
            event_id=event.id,
            calendar_id=event.calendarId or "primary",
            summary=booking.summary,
            start=booking.start.isoformat(),
            end=(booking.end or booking.start).isoformat(),
            is_all_day=booking.all_day,
            location=booking.location,
        ),
        facts.user_id,
    )
    return MailIngestOutcome.UPDATED


def _create_request(
    booking: ExtractedBooking, *, attendees: list[str] | None
) -> EventCreateRequest:
    assert booking.start is not None
    if booking.all_day:
        start_text = booking.start.date().isoformat()
        end_text = (booking.end or booking.start + timedelta(days=1)).date().isoformat()
    else:
        start_text = booking.start.isoformat()
        end_text = (booking.end or booking.start).isoformat()
    return EventCreateRequest(
        summary=booking.summary,
        description=_booking_description(booking),
        location=booking.location,
        is_all_day=booking.all_day,
        start=start_text,
        end=end_text,
        timezone=booking.timezone,
        attendees=attendees,
    )


def _booking_description(booking: ExtractedBooking) -> str:
    parts = [f"Added from mail ({booking.source})"]
    if booking.provider:
        parts.append(f"provider {booking.provider}")
    if booking.confirmation_ref:
        parts.append(f"confirmation {booking.confirmation_ref}")
    return " · ".join(parts)


def _message_key(payload: GmailNewMessagePayload) -> str:
    return payload.thread_id or payload.id or payload.message_id or payload.sender or "mail"


def _one_line(value: str | None) -> str:
    return " ".join((value or "").split())


def _proposal_facts(booking: ExtractedBooking, conflict: str | None) -> str:
    assert booking.start is not None
    lines = [
        f"- Kind: {booking.kind.value}",
        f"- Summary: {_one_line(booking.summary)}",
        f"- Start: {booking.start.isoformat()}",
        f"- End: {(booking.end or booking.start).isoformat()}",
        f"- All day: {'yes' if booking.all_day else 'no'}",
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


def _booking_from_canvas(canvas: str | None) -> ExtractedBooking | None:
    start_text = _fact(_START_RE, canvas)
    summary = _fact(_SUMMARY_RE, canvas)
    kind_text = _fact(_KIND_RE, canvas)
    if not start_text or not summary or not kind_text:
        return None
    try:
        kind = BookingKind(kind_text)
        start = datetime.fromisoformat(start_text)
    except ValueError:
        return None
    end_text = _fact(_END_RE, canvas)
    end = _when(end_text) if end_text else None
    return ExtractedBooking(
        kind=kind,
        summary=summary,
        start=_when(start.isoformat()),
        end=end,
        all_day=(_fact(_ALL_DAY_RE, canvas) or "no").lower() == "yes",
        location=_fact(_LOCATION_RE, canvas) or None,
        organizer_email=_fact(_ORGANIZER_RE, canvas) or None,
        confirmation_ref=_fact(_REF_RE, canvas) or None,
        source=_fact(_SOURCE_RE, canvas) or "gmail",
    )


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
    booking = _booking_from_canvas(doc.canvas_content)
    if booking is None or booking.start is None:
        return ProposalConfirmOutcome(todo_id=todo_id, reason="invalid_proposal")
    if not await is_paid(user_id):
        return ProposalConfirmOutcome(todo_id=todo_id, reason="unpaid")
    attendees = [booking.organizer_email] if booking.organizer_email else None
    created = await create_calendar_event(_create_request(booking, attendees=attendees), user_id)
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
            dedupe=Dedupe(key=ref.id, occurred_at=booking.start),
        )
    log.set(
        mail_ingest={
            "proposal_confirmed": todo_id,
            "event_id": created.id,
            "kind": booking.kind.value,
        }
    )
    return ProposalConfirmOutcome(
        todo_id=todo_id, confirmed=True, event_id=created.id, reason="confirmed"
    )
