"""The open-state rule: every open tracked todo has a next step that code acts on.

A tracked todo that is open, not recurring and not paused always says what it is
waiting on (waiting_on) and has a future scheduled_at within that state's limit.
Writes that would break it are refused with the problems spelled out for the
model; the worker repairs a run that ends without one.
"""

from datetime import UTC, datetime, timedelta
import zlib

from app.constants.todos import (
    CODE_SET_CHECK_SPREAD,
    MAX_NEXT_CHECK_AHEAD,
    OPEN_STATE_REPAIR_CHECK,
    TODO_ANCHORED_RECURRENCES,
    TODO_INTERVAL_RECURRENCES,
    WaitingOn,
    WakeReason,
)
from app.models.todo_models import TodoDocument, TodoUpdate
from app.services.todos.errors import OpenStateError
from app.utils.cron_utils import CronError, get_next_run_time
from app.utils.timezone import Timezone
from shared.py.wide_events import log

# A duration resolved at parse time lands a moment under its limit by validation time.
_LIMIT_SLACK = timedelta(minutes=5)

WAITING_ON_CHOICES = (
    "'time' (nothing outside to wait for, just look again then), "
    "'event' (a watch or thread will wake it; scheduled_at is the backup check), "
    "'sub_todos' (its sub-todos are doing the work; scheduled_at is the backup check), "
    "'unplanned' (captured with no plan yet; scheduled_at is when to plan it)"
)
NEXT_CHECK_HINT = (
    "Pick it by urgency: hours ('4h') when urgent, days ('3d') for normal work, "
    "up to '2w' for a loose idea."
)
#: The fields that decide a todo's next step; an update touching none cannot change it.
OPEN_STATE_FIELDS = frozenset(
    {
        "scheduled_at",
        "recurrence",
        "waiting_on",
        "pause_reason",
    }
)


def touches_open_state(update: TodoUpdate) -> bool:
    """Return whether this update sets any field that decides the todo's next step."""
    return bool(update.model_fields_set & OPEN_STATE_FIELDS)


def state_after(existing: TodoDocument, update: TodoUpdate) -> TodoDocument:
    """Return the todo as it would be once this update is written."""
    return existing.model_copy(update=update.model_dump(exclude_unset=True))


def spread_offset(todo_id: str) -> timedelta:
    """Return this todo's stable share of CODE_SET_CHECK_SPREAD, added to any check time code picks."""
    return timedelta(
        seconds=zlib.crc32(todo_id.encode()) % int(CODE_SET_CHECK_SPREAD.total_seconds())
    )


def parked_check_at(todo_id: str, now: datetime) -> datetime:
    """Return when code next looks at a todo it parked: a day out, spread per todo."""
    return now + OPEN_STATE_REPAIR_CHECK + spread_offset(todo_id)


def open_state_problems(doc: TodoDocument, now: datetime) -> list[str]:
    """Everything that keeps this todo from having a valid next step; empty when it has one."""
    if doc.completed or doc.pause_reason is not None:
        return []
    if doc.recurrence:
        if doc.scheduled_at:
            return []
        return ["recurrence needs scheduled_at: either clear recurrence or provide scheduled_at."]
    problems: list[str] = []
    if doc.waiting_on is None:
        problems.append(
            f"waiting_on is missing: say what this todo waits for: {WAITING_ON_CHOICES}."
        )
    problems.extend(_next_check_problems(doc, now))
    return problems


def _next_check_problems(doc: TodoDocument, now: datetime) -> list[str]:
    if doc.scheduled_at is None:
        return [
            "scheduled_at is missing: set when GAIA next looks at this todo, as an ISO "
            f"datetime or a duration from now. {NEXT_CHECK_HINT}"
        ]
    if doc.scheduled_at <= now:
        return ["scheduled_at is in the past: set a future next check."]
    limit = MAX_NEXT_CHECK_AHEAD
    if doc.scheduled_at - now > limit + _LIMIT_SLACK:
        waiting = doc.waiting_on.value if doc.waiting_on else "this state"
        return [
            f"scheduled_at is {(doc.scheduled_at - now).days} days out; with waiting_on="
            f"'{waiting}' the next check is at most {limit.days} days away. A longer wait is "
            "fine: look again by then and set the next check from there."
        ]
    return []


def reopened_next_step(doc: TodoDocument, timezone: str | None, now: datetime) -> TodoUpdate:
    """Return the next step a reopened todo gets back, as completing it ended its schedule.

    A recurring todo runs at its next occurrence; any other is parked to be planned.
    """
    if doc.recurrence and (next_run := next_occurrence(doc.recurrence, timezone)):
        return TodoUpdate(scheduled_at=next_run)
    return TodoUpdate(scheduled_at=parked_check_at(doc.id, now), waiting_on=WaitingOn.UNPLANNED)


def wake_reason(doc: TodoDocument) -> WakeReason:
    """Why a scheduled run of this non-recurring todo woke, once its budget was spent."""
    match doc.waiting_on:
        case WaitingOn.EVENT:
            return WakeReason.BACKUP_CHECK
        case WaitingOn.SUB_TODOS:
            return WakeReason.SUB_TODO_CHECK
        case WaitingOn.UNPLANNED:
            return WakeReason.PLAN_IT
        case WaitingOn.TIME | None:
            pass
    return WakeReason.SCHEDULED_CHECK


def require_open_state(doc: TodoDocument, now: datetime) -> None:
    """Raise OpenStateError when the todo would be left without a valid next step."""
    if problems := open_state_problems(doc, now):
        raise OpenStateError(problems)


def _relative(at: datetime, now: datetime) -> str:
    delta = at - now
    if delta <= timedelta(0):
        return "due now"
    if delta < timedelta(hours=1):
        return f"in {max(1, delta // timedelta(minutes=1))}m"
    if delta < timedelta(days=1):
        return f"in {delta // timedelta(hours=1)}h"
    return f"in {delta.days}d"


def describe_open_state(doc: TodoDocument, now: datetime) -> str:
    """One phrase saying what the todo waits on and when it next acts."""
    if doc.pause_reason is not None:
        return "paused by the system"
    when = _relative(doc.scheduled_at, now) if doc.scheduled_at else "never"
    if doc.recurrence:
        return f"repeats {doc.recurrence}, next run {when}"
    if doc.waiting_on is None:
        return f"no next step set (next run {when})"
    match doc.waiting_on:
        case WaitingOn.TIME:
            return f"next check {when}"
        case WaitingOn.EVENT:
            return f"waiting on an event, backup check {when}"
        case WaitingOn.SUB_TODOS:
            return f"waiting on its sub-todos, backup check {when}"
        case WaitingOn.UNPLANNED:
            return f"not planned yet, plan it {when}"


def next_occurrence(
    recurrence: str,
    recurrence_tz: str | None = None,
    anchor: datetime | None = None,
) -> datetime | None:
    """Return a recurring todo's next run in UTC, evaluated in recurrence_tz; None when unrecognised.

    "daily"/"weekly" keep the anchor's wall-clock time, so a late run never drifts it.
    """
    # Canonical, offset-safe zone resolution (a stored ±HH:MM won't crash here).
    home_tz = Timezone.parse_strict(recurrence_tz)
    tz = home_tz.tzinfo

    now_utc = datetime.now(UTC)

    if recurrence in TODO_INTERVAL_RECURRENCES:
        # Intervals are deltas from "now" — drift is acceptable/expected.
        return now_utc + TODO_INTERVAL_RECURRENCES[recurrence]

    if recurrence in TODO_ANCHORED_RECURRENCES:
        step = TODO_ANCHORED_RECURRENCES[recurrence]
        if anchor is None:
            # No anchor available — fall back to a plain delta from now.
            return now_utc + step
        # Anchor to the original local wall-clock time. Advance whole
        # days/weeks from the anchor until strictly after now, preserving
        # the time-of-day (and weekday for weekly).
        anchor_local = anchor.astimezone(tz)
        next_local = anchor_local
        if next_local <= now_utc:
            elapsed = now_utc.astimezone(tz) - anchor_local
            steps_to_skip = (elapsed // step) + 1
            next_local = anchor_local + step * steps_to_skip
        # In a repeated DST hour the first pass can be before now while the second is not.
        passes = (next_local, next_local.replace(fold=1))
        return min(  # pragma: no mutate — the same instant in any zone
            moment for moment in (p.astimezone(UTC) for p in passes) if moment > now_utc
        )

    # Cron expression — evaluate in the user's local timezone via the canonical
    # helper (single source of cron-in-zone math + observability).
    try:
        return get_next_run_time(recurrence, now_utc, home_tz)
    except CronError:
        log.warning("tracked_todo.next_run_unrecognised", recurrence=recurrence)
        return None
