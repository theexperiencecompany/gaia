"""A tracked todo's activity.md as its timeline: the entries code writes, as facts.

Every lifecycle event (scheduled, run, delivered, watched, failed, completed)
lands here as "- <iso> [event] key=value ...": bare facts, never a sentence code
wrote. The app shows each entry by its event's label; GAIA reads the same lines.
Lines the agent writes alongside are its own words. Kept below
tracked_todo_service so the subscription and worker layers it imports can record
without a cycle.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
import json
import re
from typing import Protocol

from app.constants.todos import ActivityActor, TodoActivityEvent, WaitingOn
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.retry import TRANSIENT_STORE_RETRY
from app.models.todo_models import TodoActivityEntry
from app.services.timeline.todo_runs import record_run_event
from app.services.todo_canvas_storage import append_activity
from shared.py.wide_events import log

#: An activity.md line that opens with its own date and time is one record: the same line
#: twice is the same entry twice, whoever wrote it.
TIMESTAMPED_ENTRY = re.compile(r"^- \d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
#: One code-written entry: its time, its event and its facts.
_CODE_ENTRY = re.compile(r"^- (\S+) \[([a-z_]+)\] ?(.*)$")
#: A value written bare: one token a reader cannot mistake; anything else is a JSON string.
_BARE_VALUE = re.compile(r"[\w@%+=:,./-]+")
#: One key=value fact, its value bare or a JSON string (one line, whatever it holds).
_FACT = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|[\w@%+=:,./-]+)(?: |$)')

#: What an entry records: each fact by its name.
ActivityFacts = Mapping[str, str | int]


def _written(value: str | int) -> str:
    text = str(value)
    return text if _BARE_VALUE.fullmatch(text) else json.dumps(text)


def activity_facts(facts: ActivityFacts) -> str:
    """Write facts as an entry carries them: key=value on one line, a value with spaces or breaks as JSON."""
    return " ".join(f"{key}={_written(value)}" for key, value in facts.items())


def activity_line(
    event: TodoActivityEvent, facts: ActivityFacts | None = None, at: datetime | None = None
) -> str:
    """Format one code-written activity.md entry: "- <iso> [event] key=value ..."."""
    stamp = (at or datetime.now(UTC)).isoformat()
    return f"- {stamp} [{event.value}] {activity_facts(facts or {})}".rstrip()


def activity_entries(activity: str | None) -> list[TodoActivityEntry]:
    """Read activity.md as entries: each code line as its event and facts, any other line as text."""
    return [_entry(line) for line in (activity or "").splitlines() if line.strip()]


def _facts(detail: str) -> dict[str, str] | None:
    """Read an entry's facts, or None when the detail is not facts (an entry from before them)."""
    facts: dict[str, str] = {}
    at = 0
    while at < len(detail):
        found = _FACT.match(detail, at)
        if found is None:
            return None
        key, value = found.groups()
        try:
            facts[key] = json.loads(value) if value.startswith('"') else value
        except json.JSONDecodeError:
            return None
        at = found.end()
    return facts


def _entry(line: str) -> TodoActivityEntry:
    match = _CODE_ENTRY.match(line)
    if match is None:
        return TodoActivityEntry(text=line.removeprefix("- "))
    stamp, name, detail = match.groups()
    try:
        at = datetime.fromisoformat(stamp)
    except ValueError:
        at = None
    if at is None or name not in TodoActivityEvent:
        return TodoActivityEntry(text=line.removeprefix("- "))
    facts = _facts(detail)
    if facts is None:
        return TodoActivityEntry(at=at, event=TodoActivityEvent(name), text=detail)
    return TodoActivityEntry(at=at, event=TodoActivityEvent(name), facts=facts)


async def record_todo_activity(
    todo_id: str, user_id: str, event: TodoActivityEvent, facts: ActivityFacts | None = None
) -> bool:
    """Append one timestamped lifecycle entry to activity.md; never raises.

    A failed append costs the entry, not the operation it records.
    """
    await record_run_event(todo_id, user_id, event, facts or {})
    try:
        return await append_activity(todo_id, user_id, activity_line(event, facts))
    except Exception as e:
        log.warning(
            "tracked_todo.activity_append_failed",
            todo_id=todo_id,
            activity_event=event.value,
            error_type=type(e).__name__,
        )
        return False


def recent_run_outcomes(activity: str | None, limit: int) -> list[str]:
    """Return the last limit finish entries GAIA wrote to a todo's log, oldest first."""
    tag = f"[{TodoActivityEvent.RUN_FINISHED.value}]"
    lines = (activity or "").splitlines()  # pragma: no mutate — no fallback holds the tag
    finished = [line for line in lines if tag in line]
    return finished[-limit:]


def run_finished_marker(run_id: str) -> str:
    """Name one run's finish entry: written once, and found by it afterwards."""
    return f"[{TodoActivityEvent.RUN_FINISHED.value}] {activity_facts({'run': run_id})} "


def run_finished_markers(run_id: str) -> tuple[str, str]:
    """Every name one run's finish entry goes by, including the sentence form written before facts."""
    return run_finished_marker(run_id), f"[{TodoActivityEvent.RUN_FINISHED.value}] run {run_id}:"


def run_finished_recorded(activity: str | None, run_id: str) -> bool:
    """Whether the log already holds this run's finish entry, in either form."""
    return activity is not None and any(
        marker in activity for marker in run_finished_markers(run_id)
    )


async def record_run_finished(todo_id: str, user_id: str, run_id: str, facts: str) -> None:
    """Append a run's finish entry exactly once, retrying a failed write with backoff.

    facts is the entry's facts as activity_facts wrote them, kept on the finished run.
    Raises the last RepositoryError once the attempts run out. A todo deleted
    meanwhile has nowhere to keep the entry, and append_activity says so.
    """
    stamp = datetime.now(UTC).isoformat()
    line = f"- {stamp} {run_finished_marker(run_id)}{facts}".rstrip()
    async for attempt in TRANSIENT_STORE_RETRY.copy():
        with attempt:
            await append_activity(todo_id, user_id, line, once=run_finished_markers(run_id))


class ScheduleFieldChanges(Protocol):
    """The fields of a todo update that change when, whether and how it runs."""

    scheduled_at: datetime | None
    recurrence: str | None
    delivery: WorkflowDelivery | None
    expires_at: datetime | None
    due_date: datetime | None

    @property
    def model_fields_set(self) -> set[str]: ...


class WaitingFieldChanges(Protocol):
    """The fields of a todo update that change what it waits on."""

    waiting_on: WaitingOn | None

    @property
    def model_fields_set(self) -> set[str]: ...


def _waiting_entry(update: WaitingFieldChanges) -> ActivityFacts | None:
    """Return the facts of the waiting fields an update set, or None when it set none."""
    if "waiting_on" not in update.model_fields_set:
        return None
    if update.waiting_on:
        return {"waiting_on": update.waiting_on.value}
    return dict[str, str]()


def _schedule_field_entries(
    update: ScheduleFieldChanges, *, by: ActivityFacts
) -> list[tuple[TodoActivityEvent, ActivityFacts]]:
    """List the activity entries for the scheduling fields an update explicitly set, and who set them."""
    fields = update.model_fields_set
    entries: list[tuple[TodoActivityEvent, ActivityFacts]] = []
    if "scheduled_at" in fields:
        entries.append(
            (TodoActivityEvent.SCHEDULED, {"run_at": update.scheduled_at.isoformat()})
            if update.scheduled_at
            else (TodoActivityEvent.SCHEDULE_CLEARED, {})
        )
    if "recurrence" in fields:
        repeats = {"recurrence": update.recurrence} if update.recurrence else {}
        entries.append((TodoActivityEvent.RECURRENCE_CHANGED, repeats))
    if "delivery" in fields and update.delivery is not None:
        entries.append((TodoActivityEvent.DELIVERY_CHANGED, {"delivery": update.delivery.value}))
    if "expires_at" in fields:
        expires = {"expires_at": update.expires_at.isoformat()} if update.expires_at else {}
        entries.append((TodoActivityEvent.EXPIRY_CHANGED, expires))
    if "due_date" in fields:
        due = {"due_date": update.due_date.isoformat()} if update.due_date else {}
        entries.append((TodoActivityEvent.DUE_DATE_CHANGED, due))
    return [(event, {**facts, **by}) for event, facts in entries]


async def record_field_changes(
    todo_id: str, user_id: str, update: ScheduleFieldChanges, *, by: ActivityFacts
) -> None:
    """Record every scheduling or delivery field an update set, and who set it."""
    for event, facts in _schedule_field_entries(update, by=by):
        await record_todo_activity(todo_id, user_id, event, facts)


def field_change_lines(
    update: ScheduleFieldChanges, *, by: ActivityFacts, at: datetime
) -> list[str]:
    """Format the entries record_field_changes appends, for a write that saves them itself."""
    return [
        activity_line(event, facts, at=at)
        for event, facts in _schedule_field_entries(update, by=by)
    ]


def waiting_change_line(
    update: WaitingFieldChanges, *, by: ActivityFacts, at: datetime
) -> str | None:
    """Format the entry for what an update changed about what the todo waits on, if anything."""
    if (facts := _waiting_entry(update)) is None:
        return None
    return activity_line(TodoActivityEvent.WAITING_CHANGED, {**facts, **by}, at=at)


async def record_waiting_change(
    todo_id: str, user_id: str, update: WaitingFieldChanges, *, by: ActivityFacts
) -> None:
    """Record what an update changed about what the todo waits on, and who changed it."""
    if (facts := _waiting_entry(update)) is not None:
        await record_todo_activity(
            todo_id, user_id, TodoActivityEvent.WAITING_CHANGED, {**facts, **by}
        )


def actor(by: ActivityActor, conversation_id: str | None = None) -> ActivityFacts:
    """Name who made a change, and the conversation it came from, as an entry's facts."""
    return {"by": by.value} | ({"conversation": conversation_id} if conversation_id else {})


def agent_actor(conversation_id: str | None) -> ActivityFacts:
    """Name GAIA, from inside an agent run, as the one who made a change."""
    return actor(ActivityActor.GAIA, conversation_id)
