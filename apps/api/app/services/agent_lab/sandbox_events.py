"""Tell the tasks with a run in a user's sandbox what happened to the sandbox itself.

Every event lands in each task's activity log. The ones that need action, because the
agent's process is gone or its work may not be saved, also start the task with the event.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

from app.db.unit_of_work import unit_of_work
from app.services.agent_lab.lab_runs import run_triggers
from app.services.tasks.engine.arriving import Pace, receive
from app.services.tasks.notes import add_to_activity
from shared.py.ids import new_object_id


class SandboxEventKind(StrEnum):
    """What happened to the sandbox; the value is the event kind the started task sees."""

    RENEWED = "sandbox_renewed"
    REPLACED = "sandbox_replaced"
    SAVE_FAILED = "save_failed"


_STARTS: Final[frozenset[SandboxEventKind]] = frozenset(
    {SandboxEventKind.REPLACED, SandboxEventKind.SAVE_FAILED}
)


@unit_of_work
async def report_sandbox_event(user_id: str, kind: SandboxEventKind, detail: str) -> int:
    """Log the event on every task with a run there and start those it needs; return how many saw it."""
    now = datetime.now(UTC)
    # One start per task, on its newest run: the task reads every run's state itself.
    newest = {
        trigger.task_id: trigger
        for trigger in sorted(await run_triggers(user_id), key=lambda each: each.created_at)
    }
    for task_id, trigger in newest.items():
        stamp = now.isoformat(timespec="seconds")
        await add_to_activity(user_id, task_id, f"- {stamp} The sandbox: {kind.value}. {detail}")
        if kind in _STARTS:
            payload: dict[str, object] = {"kind": kind.value, "event": {"detail": detail}}
            await receive(trigger, new_object_id(), payload, now, Pace(is_urgent=True))
    return len(newest)
