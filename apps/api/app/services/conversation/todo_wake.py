"""The tracked todo or workflow run that finished work reports: the entry its WorkStarted answered."""

from app.models.conversation_log_models import (
    Batch,
    ConversationState,
    Entry,
    FinishedWork,
    LoggedEntry,
    TodoRun,
    TodoWoke,
    WorkFinished,
    WorkflowFired,
    WorkOutcome,
)
from app.services.conversation.ports import ConversationLog
from shared.py.analytics.catalog.attribution import Trigger


async def _cause_of(
    log: ConversationLog, conversation_id: str, user_id: str, finished: FinishedWork
) -> Entry | None:
    """Return the log entry at cause_through that finished answers, or None."""
    if finished.cause_through <= 0:
        return None
    entries = await log.read_after(conversation_id, user_id, finished.cause_through - 1)
    cause = entries[0].entry if entries else None
    return cause if cause is not None and cause.id in finished.answers else None


async def reported_todo_run(
    log: ConversationLog, conversation_id: str, user_id: str, finished: FinishedWork
) -> TodoRun | None:
    """Return the todo run the finished work answers; None for work no todo woke."""
    cause = await _cause_of(log, conversation_id, user_id, finished)
    return cause.run if isinstance(cause, TodoWoke) else None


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


def _is_silent_work(logged: LoggedEntry) -> bool:
    """Return whether logged is a clean WorkFinished declaring nothing for the user."""
    entry = logged.entry
    return (
        isinstance(entry, WorkFinished)
        and entry.nothing_for_user
        and entry.outcome is WorkOutcome.DONE
        and not entry.awaits_decision
    )


def _silent_cause(cause: Entry | None) -> bool:
    """Return whether work caused by cause may settle silently when it declares nothing_for_user.

    Tracked todo runs and automated (non-interactive) workflow fires may settle silently;
    user chat messages and manually triggered workflows always wake comms for a reply.
    """
    if isinstance(cause, TodoWoke):
        return True
    if isinstance(cause, WorkflowFired):
        return cause.run.attribution.trigger is not Trigger.INTERACTIVE
    return False


async def nothing_to_report(
    log: ConversationLog, conversation_id: str, user_id: str, batch: Batch
) -> bool:
    """Return whether batch is only work with nothing for the user yet.

    That is a todo run or automated workflow run that finished cleanly and declared it found
    nothing; any other input (user messages, manual runs, failures, questions) needs a reply.
    """
    if not batch.waking or not all(_is_silent_work(logged) for logged in batch.waking):
        return False
    state = await log.state(conversation_id, user_id)
    for logged in batch.waking:
        finished = _finished(state, logged.seq)
        if finished is None:
            return False
        if not _silent_cause(await _cause_of(log, conversation_id, user_id, finished)):
            return False
    return True


def _finished(state: ConversationState, seq: int) -> FinishedWork | None:
    return next((item for item in state.finished_work if item.seq == seq), None)
