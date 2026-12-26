"""Which request a run's model calls are booked under in the ledger: the log entry that asked for them.

A message, a workflow's fire or a to-do's wake is one request, from the turn that hears it to the
reply that delivers its work. Everything here is read off the log, which already says what each
work answers and carries on, so a run far from the message finds the same id.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from app.constants.llm_ledger import LlmJob
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import (
    Batch,
    Entry,
    FinishedWork,
    StepClaim,
    TodoWoke,
    UserMessage,
    WorkFinished,
    WorkflowFired,
    WorkStarted,
    work_entry_id,
)
from app.services.llm_jobs import job_of_run


@dataclass(frozen=True)
class Booking:
    """The request a run is booked under, and the job it asked for; None where the run says it better."""

    request_id: str
    job: LlmJob | None = None


def request_id(conversation_id: str, entry_id: str) -> str:
    """Return the id of the request a log entry makes; an entry's own id is unique only in its conversation."""
    return f"{conversation_id}:{entry_id}"


async def booking_of_turn(
    claim: StepClaim, batch: Batch, finished: Sequence[FinishedWork]
) -> Booking:
    """Book a turn under the newest input it answers, else under the request whose finished work it only delivers.

    A turn delivering the work of several requests is the newest one's.
    """
    newest = batch.waking[-1].entry
    asked = [log.entry for log in batch.waking if not isinstance(log.entry, WorkFinished)]
    if asked or not isinstance(newest, WorkFinished):
        # A user writing in a todo's chat is chatting, whatever the todo is about.
        said = any(isinstance(entry, UserMessage) for entry in asked)
        return Booking(
            request_id(claim.conversation_id, asked[-1].id), LlmJob.CHAT if said else None
        )
    # A message handed to a running task is on the finished work, not on the task's own WorkStarted.
    answers = [
        answer for work in finished if work.task_id == newest.task_id for answer in work.answers
    ]
    return await booking_of_work(
        claim.conversation_id, claim.user_id, newest.task_id, answers=answers
    )


async def booking_of_work(
    conversation_id: str, user_id: str, task_id: str, *, answers: Sequence[str] = ()
) -> Booking:
    """Book under the newest input a task answers, through any ended work it carries on.

    Work nothing logged asked for is a request of its own, named by the first of the work.
    """
    while not answers and (started := await _started(conversation_id, user_id, task_id)):
        answers = started.answers
        if started.continues is None:
            break
        task_id = started.continues
    if not answers:
        return Booking(request_id(conversation_id, work_entry_id(task_id)))
    asked = await _entry(conversation_id, user_id, answers[-1])
    return Booking(request_id(conversation_id, answers[-1]), await _job_of(user_id, asked))


async def _started(conversation_id: str, user_id: str, task_id: str) -> WorkStarted | None:
    entry = await _entry(conversation_id, user_id, work_entry_id(task_id))
    return entry if isinstance(entry, WorkStarted) else None


async def _entry(conversation_id: str, user_id: str, entry_id: str) -> Entry | None:
    logged = await conversation_log_repository.read_log(
        conversation_id, user_id=user_id, ids=[entry_id]
    )
    return logged[0].entry if logged else None


async def _job_of(user_id: str, asked: Entry | None) -> LlmJob | None:
    if isinstance(asked, UserMessage):
        return LlmJob.CHAT
    if isinstance(asked, WorkflowFired):
        return await job_of_run(user_id, workflow_id=asked.run.workflow.id, todo_id=None)
    if isinstance(asked, TodoWoke):
        return await job_of_run(user_id, workflow_id=None, todo_id=asked.run.todo_id)
    return None
