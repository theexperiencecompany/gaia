"""Replay the reminder-claim model on the real ReminderScheduler.process_task_execution, one repository call at a time.

Real: process_task_execution, claim_task_for_execution, handle_recurring_task, get_next_run_time,
update_task_status. Stubbed at their seams, each parking at the gate the model steps: the reminder
repository (an in-memory row with the claim's status+second guard of reminders.py:150-168) and
execute_task (the delivery).
"""

from contextlib import ExitStack
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.traces import Behaviour, Step

from app.models.reminder_models import ReminderDocument, StaticReminderPayload
from app.models.scheduler_models import (
    ScheduledTaskStatus,
    TaskExecutionResult,
    TaskOutcome,
    TaskRearm,
)
from app.services.reminder_service import reminder_scheduler
from app.utils.occurrence import occurrence_bounds, occurrence_stamp

FIRST = datetime(2030, 1, 1, 9, 0, tzinfo=UTC)
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
OPERATION = {
    "read": "repo.get",
    "claim": "repo.claim",
    "deliver": "deliver",
    "rearm": "repo.set_status",
}
PHASE_GATE = {
    "read": "repo.get",
    "claim": "repo.claim",
    "deliver": "deliver",
    "rearm": "repo.set_status",
}


class _World:
    """The one reminder row the jobs share, and how often it was delivered."""

    def __init__(self, scheduler: Scheduler) -> None:
        self.scheduler = scheduler
        self.row = ReminderDocument(
            id="6812f0b3c9a14e2b7d5a91dd",
            user_id=USER_ID,
            payload=StaticReminderPayload(title="t", body="b"),
            repeat="0 9 * * *",
            scheduled_at=FIRST,
            status=ScheduledTaskStatus.SCHEDULED,
        )
        self.delivered_first = 0

    async def get(self, _task_id: str) -> ReminderDocument:
        await self.scheduler.gate("repo.get")
        return self.row.model_copy(deep=True)

    async def claim(self, _task_id: str, expected_scheduled_at: datetime | None = None) -> bool:
        await self.scheduler.gate("repo.claim")
        assert expected_scheduled_at is not None and self.row.scheduled_at is not None
        start, end = occurrence_bounds(expected_scheduled_at)
        if self.row.status != ScheduledTaskStatus.SCHEDULED or not (
            start <= self.row.scheduled_at < end
        ):
            return False
        self.row = self.row.model_copy(update={"status": ScheduledTaskStatus.EXECUTING})
        return True

    async def deliver(self, task: ReminderDocument) -> TaskExecutionResult:
        await self.scheduler.gate("deliver")
        if occurrence_stamp(FIRST) == occurrence_stamp(task.scheduled_at):  # type: ignore[arg-type]
            self.delivered_first += 1
        return TaskExecutionResult(outcome=TaskOutcome.EXECUTED, message="ok")

    async def update_task_status(
        self,
        _task_id: str,
        status: ScheduledTaskStatus,
        rearm: TaskRearm | None = None,
        user_id: str | None = None,  # noqa: ARG002 -- the real signature
    ) -> bool:
        await self.scheduler.gate("repo.set_status")
        update: dict[str, object] = {"status": status}
        if rearm is not None and rearm.scheduled_at is not None:
            update["scheduled_at"] = rearm.scheduled_at
        if rearm is not None and rearm.occurrence_count is not None:
            update["occurrence_count"] = rearm.occurrence_count
        self.row = self.row.model_copy(update=update)
        return True


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    world = _World(scheduler)

    async def take(step: Step) -> None:
        job = str(step.arguments[0])
        if step.action == "start":
            await scheduler.spawn(job, reminder_scheduler.process_task_execution("t", FIRST))
        else:
            await scheduler.step(job, OPERATION[step.action])

    async def check(state: dict[str, object]) -> None:
        armed = 1 if occurrence_stamp(world.row.scheduled_at) == occurrence_stamp(FIRST) else 2  # type: ignore[arg-type]
        _expect("status", state["status"], world.row.status.value)
        _expect("armed", state["armed"], armed)
        _expect("delivered", state["delivered"], world.delivered_first)
        phases = state["phase"]
        assert isinstance(phases, dict)
        for job, phase in phases.items():
            if phase == "done":
                _expect(f"{job} finished", "finished", scheduler.at(job))
            elif phase != "idle":
                if scheduler.at(job) == "finished":
                    raise ConformanceError(f"{job} ended early with {scheduler.outcome(job)!r}")
                _expect(f"{job}'s next step", PHASE_GATE[str(phase)], scheduler.at(job))

    with ExitStack() as stack:
        stack.enter_context(patch.object(reminder_scheduler, "get_task", world.get))
        stack.enter_context(
            patch.object(reminder_scheduler, "claim_task_for_execution", world.claim)
        )
        stack.enter_context(patch.object(reminder_scheduler, "execute_task", world.deliver))
        stack.enter_context(
            patch.object(reminder_scheduler, "update_task_status", world.update_task_status)
        )
        stack.enter_context(
            patch.object(reminder_scheduler, "reschedule_task", AsyncMock(return_value=True))
        )
        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
