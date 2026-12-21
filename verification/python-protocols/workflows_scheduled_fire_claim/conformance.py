"""Replay the scheduled-fire model on the real claim, re-arm and reaper, one Postgres statement at a time.

Real: _claim_scheduled_fire and _rearm_if_scheduled (workflow_tasks.py), the WorkflowScheduler's
claim, re-arm and _reap, the workflows repository, its unit of work, asyncpg and a migrated
Postgres (harness/postgres.py): the claim's wait on another transaction's row lock and its
re-check of the row after that commit are Postgres's own. Stubbed: the agent run between claim and
re-arm (a gate that counts runs) and arming the next ARQ job (WorkflowScheduler._enqueue_task).
Not driven: execute_workflow_by_id's other admission checks (onboarding, integrations), which
run after the claim and refuse nothing this rule is about.
"""

from collections.abc import Coroutine
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.postgres import PostgresWorld, gated_postgres
from harness.traces import Behaviour, Step

from app.constants.workflows import WorkflowDelivery
from app.db.repositories.workflows import workflow_repository
from app.models.scheduler_models import ScheduledTaskStatus
from app.models.workflow_models import (
    TriggerConfig,
    TriggerType,
    Workflow,
    WorkflowDocument,
    WorkflowStep,
)
from app.services.workflow.scheduler import workflow_scheduler
from app.workers.tasks.workflow_tasks import _claim_scheduled_fire, _rearm_if_scheduled

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
#: The occurrence both fires were stamped with; any re-arm moves trigger_next_run past it.
T1 = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
CRON = "0 9 * * *"

UPDATE = "pg.update workflows"
#: The model's actions and the gate the real code parks on for each.
OPERATION = {
    "claim": UPDATE,
    "rearm": UPDATE,
    "reap": UPDATE,
    "run": "fire.run",
    "commit": "pg.commit",
    "rollback": "pg.rollback",
}
#: Where the real code is for each model phase between steps.
PHASE_AT = {**OPERATION, "waiting": f"blocked: {UPDATE}"}


class _Runs:
    """The agent runs the fires started, counted at the gate standing in for the run."""

    def __init__(self, scheduler: Scheduler) -> None:
        self.scheduler = scheduler
        self.count = 0

    async def run(self) -> None:
        await self.scheduler.gate("fire.run")
        self.count += 1


async def replay(behaviour: Behaviour) -> None:
    """Drive the real fires and reaper through behaviour, checking them against the model after every step."""
    scheduler = Scheduler()
    runs = _Runs(scheduler)

    async with gated_postgres(scheduler) as db:
        workflow = await _seed(db)

        async def take(step: Step) -> None:
            actor = "reaper" if step.action == "reap" else str(step.arguments[0])
            if step.action == "start":
                await scheduler.spawn(actor, _actor(actor, workflow, runs))
            elif step.action == "crash":
                await scheduler.crash(actor)
            else:
                fault = step.arguments[-1] if step.action in _FAULTABLE else "none"
                await scheduler.step(
                    actor, OPERATION[step.action], None if fault == "none" else str(fault)
                )

        with patch.object(workflow_scheduler, "_enqueue_task", AsyncMock(return_value=True)):
            try:
                await follow(
                    behaviour, take, lambda state: _check(state, db, workflow, scheduler, runs)
                )
            finally:
                await scheduler.close()


_FAULTABLE = frozenset({"claim", "rearm", "reap", "commit"})


async def _seed(db: PostgresWorld) -> Workflow:
    """Store the owner and one live daily workflow armed for T1, idle (status scheduled)."""
    await db.execute("INSERT INTO users (id, email) VALUES ($1, $2)", USER_ID, "owner@example.com")
    stored = await workflow_repository.create(
        WorkflowDocument(
            user_id=USER_ID,
            title="Morning digest",
            prompt="summarise my inbox",
            steps=[WorkflowStep(id="s1", title="step", category="gmail", description="d")],
            trigger_config=TriggerConfig(
                type=TriggerType.SCHEDULE, cron_expression=CRON, next_run=T1
            ),
            delivery=WorkflowDelivery.NOW,
        )
    )
    workflow = await workflow_scheduler.get_task(stored.id)
    if not isinstance(workflow, Workflow) or workflow.status != ScheduledTaskStatus.SCHEDULED:
        raise ConformanceError(
            f"the seeded workflow is not an idle scheduled workflow: {workflow!r}"
        )
    return workflow


def _actor(name: str, workflow: Workflow, runs: _Runs) -> Coroutine[object, object, str]:
    return _reaper(workflow) if name == "reaper" else _fire(workflow, runs)


async def _fire(workflow: Workflow, runs: _Runs) -> str:
    """One ARQ job of the T1 occurrence, from its claim to its re-arm."""
    if not await _claim_scheduled_fire(workflow_scheduler, workflow.id, T1):
        return "refused"
    await runs.run()
    await _rearm_if_scheduled(workflow_scheduler, workflow, TriggerType.SCHEDULE.value)
    return "ran"


async def _reaper(workflow: Workflow) -> str:
    """Reset the row as the reaper does once it found it EXECUTING past its threshold."""
    await workflow_scheduler._reap(workflow.id, workflow, datetime.now(UTC))
    return "reaped"


async def _check(
    state: dict[str, object],
    db: PostgresWorld,
    workflow: Workflow,
    scheduler: Scheduler,
    runs: _Runs,
) -> None:
    rows = await db.fetch(
        "SELECT status, trigger_next_run FROM workflows WHERE id = $1", workflow.id
    )
    if len(rows) != 1:
        raise ConformanceError(f"the workflow row is gone: {rows!r}")
    _expect("status", state["status"], rows[0]["status"])
    _expect("next_run", state["next_run"], "T1" if rows[0]["trigger_next_run"] == T1 else "T2")
    _expect("runs", state["runs"], runs.count)
    phases, answers = state["phase"], state["answer"]
    assert isinstance(phases, dict) and isinstance(answers, dict)
    for actor, phase in phases.items():
        if phase == "idle":
            continue
        if phase == "crashed":
            _expect(f"{actor} ended", "cancelled", _answer(scheduler.outcome(actor)))
        elif phase == "done":
            _expect(f"{actor}'s answer", answers[actor], _answer(scheduler.outcome(actor)))
        else:
            _expect(f"{actor} is at", PHASE_AT[str(phase)], scheduler.at(actor))


def _answer(outcome: object) -> str:
    if isinstance(outcome, BaseException):
        return "cancelled" if type(outcome).__name__ == "CancelledError" else "failed"
    return str(outcome)


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
