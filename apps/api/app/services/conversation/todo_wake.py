"""The tracked todo run that finished work reports: the TodoWoke its WorkStarted answered."""

from app.models.conversation_log_models import (
    Batch,
    ConversationState,
    FinishedWork,
    TodoRun,
    TodoWoke,
    WorkFinished,
    WorkStarted,
)
from app.services.conversation.ports import ConversationLog


async def reported_todo_run(
    log: ConversationLog, conversation_id: str, user_id: str, finished: FinishedWork
) -> TodoRun | None:
    """Return the todo run the finished work answers; None for work no todo woke."""
    entries = await log.read_after(conversation_id, user_id, finished.cause_through - 1)
    cause = entries[0].entry if entries else None
    return cause.run if isinstance(cause, TodoWoke) and cause.id in finished.answers else None


async def todo_runs_reported(
    log: ConversationLog, conversation_id: str, user_id: str, batch: Batch
) -> list[tuple[WorkFinished, TodoRun]]:
    """Return each finished work in batch that reports a todo run, with that run."""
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
    """Return whether batch is only work with nothing for the user yet.

    That is a todo run, or work GAIA started here by itself, that declared it found nothing;
    any other input needs a reply.
    """
    works = [logged.entry for logged in batch.waking if isinstance(logged.entry, WorkFinished)]
    if len(works) < len(batch.waking) or not all(work.nothing_for_user for work in works):
        return False
    todo_work = {
        work.id for work, _run in await todo_runs_reported(log, conversation_id, user_id, batch)
    }
    others = {work.task_id for work in works if work.id not in todo_work}
    return not others or await _gaia_started(log, conversation_id, user_id, others)


async def _gaia_started(
    log: ConversationLog, conversation_id: str, user_id: str, task_ids: set[str]
) -> bool:
    """Return whether every task was started here with nobody asking: it answers nothing and carries nothing on.

    Read off the finished work too: a message handed to it while it ran is an ask it now answers.
    """
    state = await log.state(conversation_id, user_id)
    works = [item for item in state.finished_work if item.task_id in task_ids]
    if not works or any(item.answers for item in works):
        return False
    unasked = {
        logged.entry.task_id
        for logged in await log.read_after(
            conversation_id, user_id, min(item.cause_through for item in works)
        )
        if isinstance(logged.entry, WorkStarted) and logged.entry.continues is None
    }
    return task_ids <= unasked


def _finished(state: ConversationState, seq: int) -> FinishedWork | None:
    return next((item for item in state.finished_work if item.seq == seq), None)
