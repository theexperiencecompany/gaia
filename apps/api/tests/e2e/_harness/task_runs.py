"""Carrying a task's runs out as a worker does."""

from datetime import UTC, datetime

from app.db.repositories.conversations import conversation_repository
from app.db.repositories.task_runs import task_run_repository
from app.models.user_models import AuthenticatedUser
from app.services.tasks.engine.starting import run_now, start_due
from app.workers.tasks.task_run_tasks import execute_task_run
from tests.e2e._harness.background import drain_background_runs


async def run_task(owner: AuthenticatedUser, task_id: str) -> str:
    """Press Run now and let a worker carry it out; return the task's chat."""
    run = await run_now(owner.user_id, task_id, datetime.now(UTC))
    await execute_task_run({}, run.id)
    await drain_background_runs()
    chat = await conversation_repository.find_task_conversation_id(owner.user_id, task_id)
    assert chat is not None
    return chat


async def run_what_is_due(task_id: str, now: datetime | None = None) -> str | None:
    """Run the engine's tick and the job it owes; None when the tick started nothing for the task."""
    await start_due(now or datetime.now(UTC))
    run = await task_run_repository.live(task_id)
    if run is None:
        return None
    ended = await execute_task_run({}, run.id)
    await drain_background_runs()
    return ended
