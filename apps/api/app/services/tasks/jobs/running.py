"""Running a fixed job: gather, ask the model when there is something to decide, act."""

from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from functools import partial
from typing import TypeVar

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
from app.services.tasks.jobs.inbox_desk.job import INBOX_DESK_JOB
from app.services.tasks.jobs.mail_thread.job import MAIL_THREAD_JOB
from app.services.tasks.jobs.meetings.prep import MEETING_PREP_JOB
from app.services.tasks.jobs.meetings.reminder import MEETING_REMINDER_JOB
from app.services.tasks.jobs.names import JobName
from app.services.tasks.jobs.same_question.job import SAME_QUESTION_JOB
from app.services.tasks.jobs.shape import Job, JobRun, Nothing, Writer
from shared.py.wide_events import log

F = TypeVar("F")
D = TypeVar("D")

#: A run of one job, whatever it reads and decides.
RunJob = Callable[
    [TaskDocument, TaskRunDocument, Sequence[TaskEventDocument]], Awaitable[RunResult]
]


async def _run_job(
    job: Job[F, D], task: TaskDocument, run: TaskRunDocument, events: Sequence[TaskEventDocument]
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
    decision = await job.decide(wake, facts)
    summary = await job.act(wake, facts, decision, Writer(wake, job.writes))
    log.set_ns("job", name=job.name.value, outcome="decided")
    return RunResult(status="success", summary=summary)


JOBS: dict[JobName, RunJob] = {
    JobName.MAIL_THREAD: partial(_run_job, MAIL_THREAD_JOB),
    JobName.INBOX_DESK: partial(_run_job, INBOX_DESK_JOB),
    JobName.SAME_QUESTION: partial(_run_job, SAME_QUESTION_JOB),
    JobName.MEETING_PREP: partial(_run_job, MEETING_PREP_JOB),
    JobName.MEETING_REMINDER: partial(_run_job, MEETING_REMINDER_JOB),
}
