"""The task run that finished work reports: the TodoWoke its WorkStarted answered."""

from app.models.conversation_log_models import (
    Batch,
    ConversationState,
    FinishedWork,
    TodoRun,
    TodoWoke,
    WorkFinished,
)
from app.services.conversation.ports import ConversationLog


async def reported_todo_run(
    log: ConversationLog, conversation_id: str, user_id: str, finished: FinishedWork
) -> TodoRun | None:
    """Return the task run the finished work answers; None for work no task woke."""
    entries = await log.read_after(conversation_id, user_id, finished.cause_through - 1)
    cause = entries[0].entry if entries else None
    return cause.run if isinstance(cause, TodoWoke) and cause.id in finished.answers else None


async def todo_runs_reported(
    log: ConversationLog, conversation_id: str, user_id: str, batch: Batch
) -> list[tuple[WorkFinished, TodoRun]]:
    """Return each finished work in batch that reports a task run, with that run."""
    works = [logged for logged in batch.waking if isinstance(logged.entry, WorkFinished)]
    if not works:
        return []
    state = await log.state(conversation_id, user_id)
    reported: list[tuple[WorkFinished, TodoRun]] = []
    for logged in works:
        finished = _finished(state, logged.seq)
        if not isinstance(logged.entry, WorkFinished) or finished is None:
            continue
        run = await reported_todo_run(log, conversation_id, user_id, finished)
        if run is not None:
            reported.append((logged.entry, run))
    return reported


async def nothing_to_report(
    log: ConversationLog, conversation_id: str, user_id: str, batch: Batch
) -> bool:
    """Return whether batch is only work that needs no reply written.

    That is a task run that declared it found nothing, or one that ended on a question, which
    reaches the user in the run's own words; any other input needs a reply.
    """
    silent_todos = {
        work.id
        for work, _run in await todo_runs_reported(log, conversation_id, user_id, batch)
        if work.nothing_for_user or work.awaits_decision
    }
    return all(
        isinstance(logged.entry, WorkFinished) and logged.entry.id in silent_todos
        for logged in batch.waking
    )


def _finished(state: ConversationState, seq: int) -> FinishedWork | None:
    return next((item for item in state.finished_work if item.seq == seq), None)
