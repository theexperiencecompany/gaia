"""What does a run's work: a pipeline or fixed job of its own, or GAIA's agent; and the work started early."""

from collections.abc import Sequence
from datetime import datetime

from app.constants.tasks import RUN_AHEAD_WINDOW, RunCause
from app.db.repositories.task_triggers import task_trigger_repository
from app.models.task_models import (
    RunResult,
    TaskAnswer,
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
)
from app.models.workflow_execution_models import RunMode
from app.services.system_workflows.registry import RUNS_AHEAD
from app.services.system_workflows.runs import SYSTEM_RUNS
from app.services.tasks.engine.agent import do_with_agent
from app.services.tasks.jobs.names import JobName, job_name_of
from app.services.tasks.jobs.running import JOBS
from app.utils.occurrence import occurrence_stamp
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


async def do_the_work(
    task: TaskDocument, run: TaskRunDocument, events: Sequence[TaskEventDocument]
) -> RunResult | None:
    """Do a run's work: by its task's own pipeline or fixed job when it has one, else by GAIA's agent."""
    job = job_name_of(task)
    if job is not None and not _is_the_agents(job, run, events):
        return await JOBS[job](task, run, events)
    pipeline = SYSTEM_RUNS.get(task.system_key) if task.system_key is not None else None
    if pipeline is None:
        return await do_with_agent(task, run, events)
    # It tells the user itself, so the run has nothing left to deliver.
    return RunResult(
        status="success", summary=await pipeline(task.user_id), run_mode=RunMode.SYSTEM
    )


def _is_the_agents(job: JobName, run: TaskRunDocument, events: Sequence[TaskEventDocument]) -> bool:
    """Whether a run on a fixed job's task goes on with what its agent asked or was left, or is a watch of the user's."""
    if job is JobName.INBOX_DESK and run.cause is RunCause.EVENT:
        return True
    return run.cause is RunCause.RESUME and any(
        TaskAnswer.model_validate(event.payload).is_for_agent for event in events
    )


async def start_ahead(now: datetime) -> int:
    """Queue the work that must be ready before a task's time; return how many were queued.

    Each job waits in the queue until its lead begins and is keyed by the time it is for, so
    looking again while it waits adds nothing.
    """
    queued = 0
    for key, ahead in RUNS_AHEAD.items():
        begins = now + ahead.lead
        for trigger in await task_trigger_repository.due_between(
            key, after=begins, until=begins + RUN_AHEAD_WINDOW
        ):
            if trigger.next_fire_at is None:
                raise ValueError(f"trigger {trigger.id} came back as due with no time")
            stamp = occurrence_stamp(trigger.next_fire_at)
            job = await enqueue_worker_job(
                await RedisPoolManager.get_pool(),
                ahead.task,
                trigger.user_id,
                trigger.id,
                stamp,
                _job_id=f"{ahead.task}:{trigger.id}:{stamp}",
                _queue_name=ahead.queue,
                _defer_until=trigger.next_fire_at - ahead.lead,
            )
            queued += job is not None
    return queued
