"""SCAN reconciliation: Composio has no updated/deleted trigger, so the calendar is re-read.

Diffs live events against open per-event todos every cycle: new spawns, changed
facts update the todo, vanished future events complete it as cancelled. A fetch
that cannot answer for a calendar changes nothing for that user.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum

from fastapi import HTTPException

from app.constants.todos import TodoActivityEvent, TodoCompleter
from app.db.repositories.todos import todo_repository
from app.models.calendar_models import GoogleCalendarEventResource
from app.models.todo_models import ExternalRefSource, TodoDocument, TodoUpdate
from app.services.calendar.classify import (
    SkipReason,
    classify_event,
    event_span,
    external_ref_for,
    fingerprint,
)
from app.services.calendar.spawn import (
    SpawnOutcome,
    canvas_fingerprint,
    replace_event_section,
    spawn_event_todo,
)
from app.services.calendar_service import get_calendar_events
from app.services.todo_activity import record_todo_activity
from app.services.tracked_todo_service import tracked_todo_service
from app.utils.errors import IntegrationNotConnectedError
from shared.py.wide_events import log

SCAN_WINDOW_DAYS = 14
_SCAN_BACKDAYS = timedelta(days=1)


class ScanActionKind(StrEnum):
    SPAWN = "spawn"
    UPDATE = "update"
    COMPLETE = "complete"


class ScanReason(StrEnum):
    NEW = "new"
    CHANGED = "changed"
    EVENT_CANCELLED = "event_cancelled"
    DECLINED = "declined"


@dataclass(frozen=True)
class ScanAction:
    kind: ScanActionKind
    reason: ScanReason
    todo_id: str | None = None
    event: GoogleCalendarEventResource | None = None


@dataclass(frozen=True)
class ReconcileSummary:
    users_scanned: int = 0
    spawned: int = 0
    updated: int = 0
    completed: int = 0
    users_skipped: int = 0
    outcomes: tuple[SpawnOutcome, ...] = field(default_factory=tuple)


def plan_actions(
    *,
    live: list[GoogleCalendarEventResource],
    open_todos: list[TodoDocument],
    now: datetime,
) -> list[ScanAction]:
    """Return the diff between the live calendar and the open per-event todos, as actions."""
    live_by_ref: dict[str, GoogleCalendarEventResource] = {}
    for event in live:
        ref = external_ref_for(event)
        if ref is not None:
            live_by_ref.setdefault(ref.id, event)
    todos_by_ref: dict[str, TodoDocument] = {
        todo.external_ref.id: todo
        for todo in open_todos
        if todo.external_ref is not None
        and todo.external_ref.source is ExternalRefSource.CALENDAR_EVENT
    }
    actions: list[ScanAction] = []
    for ref_id, todo in todos_by_ref.items():
        if todo.pause_reason is not None:
            continue
        event = live_by_ref.get(ref_id)
        if event is None:
            if _instance_start(ref_id, now) > now:
                actions.append(
                    ScanAction(ScanActionKind.COMPLETE, ScanReason.EVENT_CANCELLED, todo.id)
                )
            continue
        actions.extend(_diff_existing(todo, event, now))
    for ref_id, event in live_by_ref.items():
        if ref_id not in todos_by_ref:
            actions.append(ScanAction(ScanActionKind.SPAWN, ScanReason.NEW, event=event))
    return actions


def _diff_existing(
    todo: TodoDocument, event: GoogleCalendarEventResource, now: datetime
) -> list[ScanAction]:
    if event.status == "cancelled":
        return [ScanAction(ScanActionKind.COMPLETE, ScanReason.EVENT_CANCELLED, todo.id)]
    if classify_event(event, now).skip_reason is SkipReason.DECLINED:
        return [ScanAction(ScanActionKind.COMPLETE, ScanReason.DECLINED, todo.id)]
    if fingerprint(event) != canvas_fingerprint(todo.canvas_content):
        return [ScanAction(ScanActionKind.UPDATE, ScanReason.CHANGED, todo.id, event)]
    return []


def _instance_start(ref_id: str, now: datetime) -> datetime:
    """Return the occurrence start encoded in a calendar ref id; unparseable reads as already past."""
    _, _, instance = ref_id.partition(":")
    try:
        if len(instance) == 10:
            return datetime.combine(date.fromisoformat(instance), time.min, tzinfo=UTC)
        parsed = datetime.fromisoformat(instance)
    except ValueError:
        return now - timedelta(days=1)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


async def reconcile_all_calendar_todos(*, now: datetime | None = None) -> ReconcileSummary:
    """One SCAN cycle over every user holding an open per-event todo (the bounded set)."""
    at = now or datetime.now(UTC)
    open_todos = await todo_repository.list_open_by_external_ref_source(
        ExternalRefSource.CALENDAR_EVENT
    )
    by_user: dict[str, list[TodoDocument]] = {}
    for todo in open_todos:
        by_user.setdefault(todo.user_id, []).append(todo)
    totals = ReconcileSummary(users_scanned=len(by_user))
    outcomes: list[SpawnOutcome] = []
    for user_id, todos in by_user.items():
        summary = await _reconcile_user(user_id, todos, at)
        outcomes.extend(summary.outcomes)
        totals = ReconcileSummary(
            users_scanned=totals.users_scanned,
            spawned=totals.spawned + summary.spawned,
            updated=totals.updated + summary.updated,
            completed=totals.completed + summary.completed,
            users_skipped=totals.users_skipped + summary.users_skipped,
            outcomes=(),
        )
    return ReconcileSummary(
        users_scanned=totals.users_scanned,
        spawned=totals.spawned,
        updated=totals.updated,
        completed=totals.completed,
        users_skipped=totals.users_skipped,
        outcomes=tuple(outcomes),
    )


async def _reconcile_user(
    user_id: str, open_todos: list[TodoDocument], at: datetime
) -> ReconcileSummary:
    try:
        response = await get_calendar_events(
            user_id,
            time_min=(at - _SCAN_BACKDAYS).isoformat(),
            time_max=(at + timedelta(days=SCAN_WINDOW_DAYS)).isoformat(),
            fetch_all=True,
        )
    except (IntegrationNotConnectedError, HTTPException) as exc:
        log.warning(
            "calendar_scan.unavailable",
            user_id=user_id,
            error_type=type(exc).__name__,
        )
        return ReconcileSummary(users_scanned=1, users_skipped=1)
    if response.calendars_failed:
        # A calendar that could not answer holds events we cannot call deleted.
        log.warning(
            "calendar_scan.partial_fetch",
            user_id=user_id,
            calendars_failed=len(response.calendars_failed),
        )
        return ReconcileSummary(users_scanned=1, users_skipped=1)

    actions = plan_actions(live=response.events, open_todos=open_todos, now=at)
    spawned = updated = completed = 0
    outcomes: list[SpawnOutcome] = []
    for action in actions:
        if action.kind is ScanActionKind.SPAWN and action.event is not None:
            outcome = await spawn_event_todo(user_id, action.event, now=at)
            outcomes.append(outcome)
            spawned += outcome.spawned
        elif action.kind is ScanActionKind.UPDATE and action.todo_id and action.event:
            await _apply_update(user_id, action)
            updated += 1
        elif action.kind is ScanActionKind.COMPLETE and action.todo_id:
            await _apply_complete(user_id, action)
            completed += 1
    log.set(
        calendar_scan={
            "user_id": user_id,
            "spawned": spawned,
            "updated": updated,
            "completed": completed,
        }
    )
    return ReconcileSummary(
        users_scanned=1,
        spawned=spawned,
        updated=updated,
        completed=completed,
        outcomes=tuple(outcomes),
    )


async def _apply_update(user_id: str, action: ScanAction) -> None:
    event = action.event
    todo = await todo_repository.get(action.todo_id or "", user_id=user_id)
    if todo is None or event is None:
        return
    _, end_at, _ = event_span(event)
    await todo_repository.update(
        todo.id,
        user_id=user_id,
        update=TodoUpdate(
            title=(event.summary or "").strip() or todo.title,
            due_date=end_at,
            canvas_content=replace_event_section(
                todo.canvas_content, event, classify_event(event, datetime.now(UTC))
            ),
        ),
    )
    await record_todo_activity(
        todo.id,
        user_id,
        TodoActivityEvent.MAINTENANCE,
        "calendar event changed; todo refreshed from the calendar",
    )


async def _apply_complete(user_id: str, action: ScanAction) -> None:
    if action.todo_id is None:
        return
    detail = (
        "declined the calendar event"
        if action.reason is ScanReason.DECLINED
        else "calendar event was cancelled or deleted"
    )
    await tracked_todo_service.complete_tracked_todo(
        action.todo_id,
        user_id,
        summary=f"Closed by calendar scan: {detail}.",
        by=TodoCompleter.SYSTEM,
    )
