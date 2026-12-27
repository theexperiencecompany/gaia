"""Ending the work GAIA is in the middle of on a task the user stopped, finished, took back or deleted."""

from functools import partial

from app.db.repositories.conversations import conversation_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.unit_of_work import current_unit
from app.services.conversation.work_log import record_user_stop


async def stop_work_on(user_id: str, task_id: str) -> None:
    """Stop the run a task is in the middle of, as the Stop beside its live steps does; nothing when none is."""
    run = await task_run_repository.live(task_id)
    if run is None:
        return
    chat_id = await conversation_repository.find_task_conversation_id(user_id, task_id)
    if chat_id is not None:
        await record_user_stop(chat_id, user_id, f"task:{run.id}")


def stop_work_once_saved(user_id: str, task_id: str) -> None:
    """Stop the task's run once this transaction commits: a run ending needs the task it holds."""
    current_unit().after_commit(partial(stop_work_on, user_id, task_id))
