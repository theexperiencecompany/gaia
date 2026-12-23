"""Running a fixed job: gather, ask the model when there is something to decide, act."""

from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import TypeVar

from pydantic import BaseModel

from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.users import user_repository
from app.models.task_models import (
    RunResult,
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
    TaskRunUpdate,
)
from app.models.workflow_execution_models import RunMode
from app.services.checked_call import checked_structured_call
from app.services.tasks.jobs.mail_thread.job import MAIL_THREAD_JOB
from app.services.tasks.jobs.names import JobName
from app.services.tasks.jobs.shape import Job, JobRun, Nothing, Writer
from shared.py.wide_events import log

F = TypeVar("F")
D = TypeVar("D", bound=BaseModel)

#: A run of one job, whatever it reads and decides.
RunJob = Callable[
    [TaskDocument, TaskRunDocument, Sequence[TaskEventDocument]], Awaitable[RunResult]
]


def _runs(job: Job[F, D]) -> RunJob:
    async def run_job(
        task: TaskDocument, run: TaskRunDocument, events: Sequence[TaskEventDocument]
    ) -> RunResult:
        """Do a run by its job. What the job leaves for GAIA's agent starts a run of its own."""
        user = await user_repository.get(task.user_id)
        if user is None:
            raise LookupError(f"task {task.id} belongs to no user")
        wake = JobRun(task=task, run=run, events=events, user=user, now=datetime.now(UTC))
        # Written first: a run that breaks off as a job is known to be safe to try again.
        await task_run_repository.update(
            run.id, user_id=run.user_id, update=TaskRunUpdate(run_mode=RunMode.JOB)
        )
        facts = await job.gather(wake)
        if isinstance(facts, Nothing):
            log.set_ns("job", name=job.name.value, outcome="nothing", is_over=facts.is_over)
            return RunResult(status="success", summary=facts.summary, ends_task=facts.is_over)
        asked = job.ask(wake, facts)
        decision = await checked_structured_call(task.user_id, asked.prompt, asked.call)
        summary = await job.act(wake, facts, decision, Writer(wake, job.writes))
        log.set_ns("job", name=job.name.value, outcome="decided")
        return RunResult(status="success", summary=summary)

    return run_job


JOBS = {JobName.MAIL_THREAD: _runs(MAIL_THREAD_JOB)}
