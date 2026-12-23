"""Bringing back what an app's death stopped, once any account of it connects."""

from app.services.tasks.engine.circumstances import app_connected
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def resume_paused_work_task(
    _ctx: ArqJobContext,
    user_id: str,
    integration_id: str,
    account_id: str | None,
    primary_live: bool,
) -> str:
    """Switch the app's tasks and listeners back on; a failure raises so the job records it."""
    log.set(user_id=user_id, integration_id=integration_id)
    resumed = await app_connected(user_id, integration_id, account_id, is_primary_live=primary_live)
    return f"resume_paused_work {integration_id}: {resumed} tasks"
