"""Spawn the one tracked todo per calendar occurrence, with its T-60/T-10 watches."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
import re

from app.constants.todos import WaitingOn
from app.db.repositories.calendar import calendar_repository
from app.decorators.entitlements import is_paid
from app.models.calendar_models import CalendarPreferencesDocument, GoogleCalendarEventResource
from app.models.todo_models import TodoUpdate
from app.models.trigger_subscription_models import (
    ConditionMatch,
    ConditionOperator,
    SubscriptionAction,
    SubscriptionCondition,
)
from app.services.analytics_service import capture
from app.services.calendar.classify import (
    Classification,
    EventKind,
    PacketDepth,
    SkipReason,
    classify_event,
    event_span,
    external_ref_for,
    fingerprint,
    instance_start_iso,
)
from app.services.calendar.packet import PacketContext, deliver_calendar_packet
from app.services.canvas_markdown import remove_section, with_section_appended
from app.services.todos.errors import ExternalRefTakenError
from app.services.tracked_todo_service import CANVAS_TEMPLATE, tracked_todo_service
from app.services.triggers.subscription_service import register_subscription
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.calendars import CalendarTodoSpawned
from shared.py.analytics.client import Dedupe
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.wide_events import log

EVENT_SECTION = "Event"
EVENT_TITLE_FALLBACK = "Untitled event"
EVENT_DONE_WHEN = ("The event has ended", "Its packet was delivered, or it needed none")

_FINGERPRINT_RE = re.compile(r"^- Fingerprint: ([0-9a-f]{64})$", re.MULTILINE)
_BACKUP_CAP = timedelta(days=13)
_ALL_DAY_PACKET_LEAD_MINUTES = 1440
_DEFAULT_PREP_LEAD_MINUTES = 60
_DEFAULT_PACKET_LEAD_MINUTES = 10


class SpawnReason(StrEnum):
    SPAWNED = "spawned"
    EXISTS = "exists"
    SKIPPED = "skipped"
    UNPAID = "unpaid"


@dataclass(frozen=True)
class SpawnOutcome:
    todo_id: str | None
    reason: SpawnReason
    reopened: bool = False
    skip_reason: SkipReason | None = None

    @property
    def spawned(self) -> bool:
        return self.reason is SpawnReason.SPAWNED


async def spawn_event_todo(
    user_id: str,
    event: GoogleCalendarEventResource,
    *,
    now: datetime | None = None,
) -> SpawnOutcome:
    """Open (or reuse) the occurrence's todo and arm its prep/packet watches."""
    at = now or datetime.now(UTC)
    classification = classify_event(event, at)
    if not classification.should_spawn:
        log.set(
            calendar_spawn={
                "event_id": event.id,
                "skipped": classification.skip_reason.value if classification.skip_reason else None,
            }
        )
        return SpawnOutcome(None, SpawnReason.SKIPPED, skip_reason=classification.skip_reason)
    if event.id is None:
        return SpawnOutcome(None, SpawnReason.SKIPPED, skip_reason=SkipReason.NO_START)
    prefs = await calendar_repository.get_for_user(user_id)
    if classification.is_all_day and prefs is not None and not prefs.all_day_reminders:
        return SpawnOutcome(None, SpawnReason.SKIPPED, skip_reason=SkipReason.ALL_DAY)
    if not await is_paid(user_id):
        log.set(calendar_spawn={"event_id": event.id, "unpaid": True})
        return SpawnOutcome(None, SpawnReason.UNPAID)

    start_at, end_at, _ = event_span(event)
    ref = external_ref_for(event)
    if start_at is None or ref is None:  # classify already refused these; belt and braces
        return SpawnOutcome(None, SpawnReason.SKIPPED, skip_reason=SkipReason.NO_START)
    todo_id, reopened, reason = await _create_todo(
        user_id, event, classification, start_at, end_at, at
    )
    await _register_watches(
        WatchContext(
            user_id=user_id,
            todo_id=todo_id,
            event=event,
            classification=classification,
            start_at=start_at,
            end_at=end_at,
            at=at,
            prefs=prefs,
        )
    )
    lead_bucket = _lead_bucket(classification, start_at, at, prefs)
    if lead_bucket == "late":
        await _deliver_late_packet(user_id, todo_id, event, classification, start_at, end_at)
    _capture_spawned(user_id, event, classification, start_at, lead_bucket)
    log.set(
        calendar_spawn={
            "event_id": event.id,
            "todo_id": todo_id,
            "kind": classification.kind.value,
            "reason": reason.value,
        }
    )
    return SpawnOutcome(todo_id, reason, reopened=reopened)


async def _create_todo(
    user_id: str,
    event: GoogleCalendarEventResource,
    classification: Classification,
    start_at: datetime,
    end_at: datetime | None,
    at: datetime,
) -> tuple[str, bool, SpawnReason]:
    title = (event.summary or "").strip() or EVENT_TITLE_FALLBACK
    backup = min(end_at or start_at, at + _BACKUP_CAP)
    if backup <= at:
        backup = at + timedelta(minutes=1)
    try:
        creation = await tracked_todo_service.create_tracked_todo(
            user_id,
            title,
            description=f"Proactive todo for calendar event '{title}'.",
            labels=["calendar-event"],
            initial_canvas=event_canvas(event, classification),
            external_ref=external_ref_for(event),
            schedule=TodoUpdate(
                waiting_on=WaitingOn.EVENT,
                scheduled_at=backup,
                due_date=end_at or start_at,
            ),
            done_when=EVENT_DONE_WHEN,
        )
    except ExternalRefTakenError as taken:
        # A retry (or the SCAN heal pass) finds the holder: reuse it, re-arm below.
        existing_id = taken.existing.id
        if existing_id is None:
            raise
        return existing_id, False, SpawnReason.EXISTS
    if creation.todo.id is None:
        raise RuntimeError("tracked todo creation returned no id")
    return creation.todo.id, creation.reopened, SpawnReason.SPAWNED


@dataclass(frozen=True)
class WatchContext:
    user_id: str
    todo_id: str
    event: GoogleCalendarEventResource
    classification: Classification
    start_at: datetime
    end_at: datetime | None
    at: datetime
    prefs: CalendarPreferencesDocument | None


async def _register_watches(watch: WatchContext) -> None:
    prefs = watch.prefs
    classification = watch.classification
    prep_lead = prefs.prep_lead_minutes if prefs is not None else _DEFAULT_PREP_LEAD_MINUTES
    packet_lead = prefs.packet_lead_minutes if prefs is not None else _DEFAULT_PACKET_LEAD_MINUTES
    minutes_until = (watch.start_at - watch.at).total_seconds() / 60
    if classification.prep_needed and not classification.is_all_day and minutes_until > prep_lead:
        await _register_watch(watch, SubscriptionAction.EXECUTE, prep_lead, False)
    if classification.packet_depth is not PacketDepth.SILENT:
        minutes = _ALL_DAY_PACKET_LEAD_MINUTES if classification.is_all_day else packet_lead
        await _register_watch(watch, SubscriptionAction.NOTIFY, minutes, classification.is_all_day)


async def _register_watch(
    watch: WatchContext,
    action: SubscriptionAction,
    minutes_before_start: int,
    include_all_day: bool,
) -> None:
    await register_subscription(
        todo_id=watch.todo_id,
        user_id=watch.user_id,
        trigger_name="calendar_event_starting_soon",
        conditions=[
            SubscriptionCondition(
                field_name="event_id",
                operator=ConditionOperator.EQUALS,
                value=watch.event.id or "",
            )
        ],
        action=action,
        match=ConditionMatch.ALL,
        trigger_data={
            "calendar_ids": ["all"],
            "minutes_before_start": minutes_before_start,
            "include_all_day": include_all_day,
        },
        max_fires=1,
        expires_at=watch.end_at,
    )


async def _deliver_late_packet(
    user_id: str,
    todo_id: str,
    event: GoogleCalendarEventResource,
    classification: Classification,
    start_at: datetime,
    end_at: datetime | None,
) -> None:
    await deliver_calendar_packet(
        PacketContext(
            user_id=user_id,
            todo_id=todo_id,
            event_id=event.id or "",
            occurrence_key=f"{event.id}:{instance_start_iso(event)}",
            lead_bucket="late",
            title=(event.summary or "").strip() or EVENT_TITLE_FALLBACK,
            start_at=start_at,
            end_at=end_at,
            location=event.location,
            join_url=None,
            brief_lines=(),
            event_kind=classification.kind.value,
            packet_depth=classification.packet_depth.value,
        )
    )


def _lead_bucket(
    classification: Classification,
    start_at: datetime,
    at: datetime,
    prefs: CalendarPreferencesDocument | None,
) -> str:
    if classification.is_all_day:
        return "t24h"
    packet_lead = prefs.packet_lead_minutes if prefs is not None else _DEFAULT_PACKET_LEAD_MINUTES
    minutes_until = (start_at - at).total_seconds() / 60
    return "late" if minutes_until <= packet_lead else "t10"


def _capture_spawned(
    user_id: str,
    event: GoogleCalendarEventResource,
    classification: Classification,
    start_at: datetime,
    lead_bucket: str,
) -> None:
    with analytics_context(worker_context(Trigger.INTEGRATION_TRIGGER)):
        capture(
            UserId(user_id),
            CalendarTodoSpawned(
                event_kind=classification.kind.value,
                packet_depth=classification.packet_depth.value,
                lead_bucket=lead_bucket,
                is_recurring=classification.is_recurring,
            ),
            dedupe=Dedupe(key=f"{event.id}:{instance_start_iso(event)}", occurred_at=start_at),
        )


def event_canvas(event: GoogleCalendarEventResource, classification: Classification) -> str:
    """Return the template canvas with the Event facts section the prep run and SCAN read."""
    title = (event.summary or "").strip() or EVENT_TITLE_FALLBACK
    canvas = CANVAS_TEMPLATE.format(title=title)
    return with_section_appended(canvas, EVENT_SECTION, event_facts(event, classification))


def replace_event_section(
    canvas: str | None, event: GoogleCalendarEventResource, classification: Classification
) -> str:
    """Rewrite the Event section of an existing canvas after a SCAN-detected change."""
    without, _ = remove_section(canvas or "", EVENT_SECTION)
    return with_section_appended(without, EVENT_SECTION, event_facts(event, classification))


def canvas_fingerprint(canvas: str | None) -> str | None:
    """Return the fingerprint recorded in the Event section; None when it was rewritten away."""
    if not canvas:
        return None
    match = _FINGERPRINT_RE.search(canvas)
    return match.group(1) if match else None


def event_facts(event: GoogleCalendarEventResource, classification: Classification) -> str:
    start_at, end_at, all_day = event_span(event)
    lines = [
        f"- Event: {event.id} on calendar {event.calendarId or 'primary'}",
        f"- Starts: {instance_start_iso(event)}",
    ]
    if end_at is not None and not all_day:
        lines.append(f"- Ends: {end_at.isoformat()}")
    timezone_name = event.start.timeZone if event.start is not None else None
    if timezone_name:
        lines.append(f"- Timezone: {timezone_name}")
    if event.location:
        lines.append(f"- Location: {event.location}")
    if event.organizer is not None and not event.organizer.is_self:
        organizer = event.organizer_name
        if organizer:
            lines.append(f"- Organizer: {organizer}")
    others = [
        attendee.email
        for attendee in event.attendees or []
        if not attendee.is_self and not attendee.resource and attendee.email
    ]
    if others:
        lines.append(f"- Attendees: {', '.join(sorted(others))}")
    lines.append(
        f"- Kind: {classification.kind.value}, packet: {classification.packet_depth.value}, "
        f"prep: {'yes' if classification.prep_needed else 'no'}"
    )
    lines.append(f"- Fingerprint: {fingerprint(event)}")
    lines.append(f"- {_prep_instruction(classification)}")
    return "\n".join(lines)


def _prep_instruction(classification: Classification) -> str:
    keep_brief = "Keep the brief in ## Context bullets; the packet quotes its first lines."
    if not classification.prep_needed:
        return f"PREP: none needed for this kind. {keep_brief}"
    if classification.kind is EventKind.TRAVEL:
        scope = "trip legs and logistics (confirmations, addresses, check-in/entry details)"
    elif classification.kind is EventKind.EXTERNAL_MEETING:
        scope = (
            "external attendees (who they are, their company, recent news), recent mail "
            "threads and memory: agenda/talking points, people context, open items, docs/links"
        )
    else:
        scope = "memory and open todos for the attendees: agenda and open items to raise"
    return f"PREP: research {scope}. {keep_brief}"
