"""Workflow scheduler extending BaseSchedulerService for robust scheduling."""

from datetime import UTC, datetime, timedelta
from typing import override

from arq import ArqRedis

from app.constants.log_tags import LogTag
from app.constants.workflows import EXECUTE_WORKFLOW_TASK
from app.db.repositories.workflows import workflow_repository
from app.models.scheduler_models import (
    BaseScheduledTask,
    DeactivationReason,
    EnqueueOutcome,
    ScheduleConfig,
    ScheduledTaskStatus,
    TaskExecutionResult,
    TaskOutcome,
    TaskRearm,
)
from app.models.workflow_models import (
    TriggerType,
    Workflow,
)
from app.services.scheduler_metrics import ScheduledTaskKind
from app.services.scheduler_service import BaseSchedulerService
from app.services.system_workflows.behaviour import RunAhead
from app.services.system_workflows.registry import behaviour_of
from app.utils.occurrence import occurrence_stamp
from app.workers.queue import enqueue_worker_job
from shared.py.wide_events import log

# How long a workflow may sit in EXECUTING before the recovery scan treats it
# as a crashed fire and resets it to SCHEDULED. Set well above any real
# workflow run so a legitimately long execution is never reaped.
STALE_EXECUTING_THRESHOLD = timedelta(hours=1)

# The run-states a WORKFLOW may legitimately hold: scheduled (armed/idle) ->
# executing (claimed fire) -> scheduled (re-armed) or completed (terminal).
# A workflow encodes liveness via `activated`, not `status`; other values are a bug.
WORKFLOW_RUN_STATUSES: frozenset[ScheduledTaskStatus] = frozenset(
    {
        ScheduledTaskStatus.SCHEDULED,
        ScheduledTaskStatus.EXECUTING,
        ScheduledTaskStatus.COMPLETED,
    }
)


class WorkflowScheduler(BaseSchedulerService):
    """
    Workflow scheduler using BaseSchedulerService foundation.

    Inherits all robust scheduling capabilities:
    - Recurring task logic with occurrence counting
    - Status management (SCHEDULED → EXECUTING → COMPLETED)
    - ARQ integration for reliable job queuing
    - Cron expression handling
    - stop_after and max_occurrences support
    """

    kind = ScheduledTaskKind.WORKFLOW

    @override
    def get_job_name(self) -> str:
        """Get the ARQ job name for workflow processing."""
        return EXECUTE_WORKFLOW_TASK

    @override
    async def _enqueue_task(self, task_id: str, scheduled_at: datetime) -> bool:
        """Enqueue a fire on the queue its workflow declares, and the work it starts ahead of itself."""
        workflow = await workflow_repository.get(task_id)
        behaviour = behaviour_of(workflow.system_workflow_key if workflow else None)
        outcome = await self._enqueue_on(task_id, scheduled_at, behaviour.queue)
        # The fire just went out on this pool, so it is set whenever there is work ahead.
        if (
            outcome is EnqueueOutcome.ENQUEUED
            and behaviour.run_ahead is not None
            and self.arq_pool is not None
        ):
            await self._enqueue_run_ahead(self.arq_pool, task_id, scheduled_at, behaviour.run_ahead)
        return outcome.armed

    @staticmethod
    async def _enqueue_run_ahead(
        pool: ArqRedis, task_id: str, scheduled_at: datetime, ahead: RunAhead
    ) -> None:
        """Enqueue ahead.task to run ahead.lead before the fire; a fire closer than that starts none."""
        # A naive armed time is UTC, as the fire's own enqueue reads it.
        armed_for = scheduled_at if scheduled_at.tzinfo else scheduled_at.replace(tzinfo=UTC)
        start = armed_for - ahead.lead
        if start <= datetime.now(UTC):
            log.set_ns("workflow", run_ahead="too_close")
            return
        stamp = occurrence_stamp(armed_for)
        job = await enqueue_worker_job(
            pool,
            ahead.task,
            task_id,
            stamp,
            _job_id=f"{ahead.task}:{task_id}:{stamp}",
            _queue_name=ahead.queue,
            _defer_until=start,
        )
        log.set_ns("workflow", run_ahead="enqueued" if job is not None else "already_enqueued")

    @override
    def _build_job_args(
        self, task_id: str, scheduled_at: datetime
    ) -> tuple[str, dict[str, object]]:
        """Mark scheduler-originated fires so the executor re-arms the next occurrence.

        scheduled_for pins the occurrence this job was armed for — ARQ has no
        job cancellation, so after a reschedule the old deferred job still
        fires; the worker compares the stamp against trigger_config.next_run
        and skips stale fires instead of running at the original time.
        """
        return (
            task_id,
            {
                "trigger_type": TriggerType.SCHEDULE.value,
                "scheduled_for": occurrence_stamp(scheduled_at),
            },
        )

    @override
    async def claim_task_for_execution(
        self, task_id: str, expected_occurrence: datetime | None = None
    ) -> bool:
        """Atomically claim a live, idle workflow for a fire (SCHEDULED -> EXECUTING).

        Verifies both liveness (activated) and run-state (status="scheduled");
        False if either fails (already claimed, or deactivated with a stale
        ARQ job still queued). expected_occurrence also rejects a fire since
        rescheduled away; legacy jobs without a stamp claim as before.
        """
        return await workflow_repository.claim_for_execution(
            task_id, expected_next_run=expected_occurrence
        )

    @override
    async def get_task(self, task_id: str, user_id: str | None = None) -> Workflow | None:
        """Get a workflow by ID, or None if not found."""
        try:
            if user_id:
                return await workflow_repository.get_for_user(task_id, user_id)
            return await workflow_repository.get(task_id)
        except Exception as e:
            log.error(
                f"{LogTag.WORKFLOW} Error fetching workflow",
                task_id=task_id,
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
            )
            return None

    @override
    async def execute_task(self, task: BaseScheduledTask) -> TaskExecutionResult:
        """Execute a workflow task via the BaseSchedulerService interface.

        ARQ jobs call execute_workflow_by_id directly, so nothing reaches this
        today; the base class requires it, and the one implementation is the
        real fire. Calling the agent path directly here ran a workflow with no
        quota check, no execution record and no playbook.
        """
        try:
            workflow: Workflow | None = task if isinstance(task, Workflow) else None
            if not workflow:
                raise ValueError("Task must be a Workflow instance")

            # Deferred import: breaks circular dependency: worker task modules import this scheduler/service stack
            from app.workers.tasks import execute_workflow_by_id  # noqa: PLC0415 -- deferred

            log.set(workflow={"id": workflow.id, "status": "executing"})
            log.info(f"{LogTag.WORKFLOW} Executing workflow", id=workflow.id)

            if not workflow.id:
                raise ValueError("Workflow ID is required for execution")

            message = await execute_workflow_by_id({}, workflow.id)
            return TaskExecutionResult(outcome=TaskOutcome.EXECUTED, message=message)
        except Exception as e:
            log.error(
                f"{LogTag.WORKFLOW} Error executing workflow",
                id=task.id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return TaskExecutionResult(
                outcome=TaskOutcome.FAILED, message=f"Workflow execution failed: {e!s}"
            )

    @override
    async def pause_for_reason(self, task: BaseScheduledTask, reason: DeactivationReason) -> None:
        """Deactivate the workflow with reason: a workflow's liveness is activated, not status."""
        if not task.id:
            raise ValueError("Workflow ID is required to deactivate")
        # Deferred import: WorkflowService imports this scheduler at module load.
        from app.services.workflow.service import WorkflowService  # noqa: PLC0415 -- deferred

        await WorkflowService.deactivate_workflow(task.id, task.user_id, reason=reason)

    @override
    async def update_task_status(
        self,
        task_id: str,
        status: ScheduledTaskStatus,
        rearm: TaskRearm | None = None,
        user_id: str | None = None,
    ) -> bool:
        """Update workflow status and its re-arm fields."""
        if status not in WORKFLOW_RUN_STATUSES:
            raise ValueError(
                f"Workflow {task_id}: refusing to write status={status.value!r}. "
                f"Workflow liveness is governed by `activated`; status is run-state "
                f"only ({sorted(s.value for s in WORKFLOW_RUN_STATUSES)})."
            )

        try:
            matched = await workflow_repository.set_status(
                task_id, status, user_id=user_id, rearm=rearm or TaskRearm()
            )

            if matched:
                log.set(workflow={"id": task_id, "status": status.value})
                log.info(
                    f"{LogTag.WORKFLOW} Updated workflow status to",
                    task_id=task_id,
                    status=status.value,
                )
                return True
            log.warning(
                f"{LogTag.WORKFLOW} No workflow updated for", task_id=task_id, user_id=user_id
            )
            return False

        except Exception as e:
            log.error(
                f"{LogTag.WORKFLOW} Error updating workflow",
                task_id=task_id,
                error=str(e),
                error_type=type(e).__name__,
                user_id=user_id,
            )
            return False

    @override
    async def get_pending_task(self, current_time: datetime) -> list[BaseScheduledTask]:
        """Return recurring (cron) workflows that are due and activated.

        The cron filter is load-bearing: every Workflow defaults to
        status="scheduled" (even non-cron ones), so without it the recovery
        scan would re-run them every pass. The due-filter itself lives on
        find_pending_before, shared with the reminder scan.
        """
        pending: list[BaseScheduledTask] = []
        pending.extend(await workflow_repository.find_pending_before(current_time))
        return pending

    async def schedule_workflow_execution(
        self,
        workflow_id: str,
        scheduled_at: datetime,
        repeat: str | None = None,
        max_occurrences: int | None = None,
        stop_after: datetime | None = None,
    ) -> bool:
        """Schedule workflow execution using BaseSchedulerService."""
        try:
            # Create schedule configuration
            schedule_config = ScheduleConfig(
                scheduled_at=scheduled_at,
                repeat=repeat,
                max_occurrences=max_occurrences,
                stop_after=stop_after,
            )

            # Use the robust BaseSchedulerService scheduling
            success = await self.schedule_task(workflow_id, schedule_config)

            if success:
                log.info(
                    f"{LogTag.WORKFLOW} Scheduled workflow {workflow_id} for execution at {scheduled_at}"
                    + (f" with repeat '{repeat}'" if repeat else "")
                )
            else:
                log.error(
                    f"{LogTag.WORKFLOW} Failed to schedule workflow",
                    workflow_id=workflow_id,
                )

            return success

        except Exception as e:
            log.error(
                f"{LogTag.WORKFLOW} Error scheduling workflow",
                workflow_id=workflow_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return False

    async def reschedule_workflow(self, workflow_id: str, new_scheduled_at: datetime) -> bool:
        """Reschedule an existing workflow to the trigger's new next run."""
        try:
            db_success = await self.update_task_status(
                workflow_id,
                ScheduledTaskStatus.SCHEDULED,
                TaskRearm(scheduled_at=new_scheduled_at),
            )

            if not db_success:
                log.error(
                    f"{LogTag.WORKFLOW} Failed to update workflow in database",
                    workflow_id=workflow_id,
                )
                return False

            # Actually reschedule in ARQ queue
            arq_success = await self.reschedule_task(workflow_id, new_scheduled_at)

            if arq_success:
                log.info(
                    f"{LogTag.WORKFLOW} Rescheduled workflow for",
                    workflow_id=workflow_id,
                    new_scheduled_at=new_scheduled_at,
                )
            else:
                log.error(
                    f"{LogTag.WORKFLOW} Failed to reschedule workflow in ARQ queue",
                    workflow_id=workflow_id,
                )

            return arq_success

        except Exception as e:
            log.error(
                f"{LogTag.WORKFLOW} Error rescheduling workflow",
                workflow_id=workflow_id,
                error=str(e),
                error_type=type(e).__name__,
            )
            return False

    @override
    async def find_stale_executing(self, cutoff: datetime) -> list[BaseScheduledTask]:
        """Activated workflows wedged in EXECUTING since before cutoff.

        activated is the workflow-only liveness axis: a deactivated workflow
        must stay parked rather than be re-armed by the shared reaper.
        """
        return list(await workflow_repository.find_stale_executing(cutoff))


# Global instance for backward compatibility
workflow_scheduler = WorkflowScheduler()
