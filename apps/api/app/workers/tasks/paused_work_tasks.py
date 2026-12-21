"""Resume what a dead sign-in paused, queued by every connect of the integration."""

from app.services.workflow.integration_pause import resume_paused_work
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def resume_paused_work_task(
    _ctx: ArqJobContext,
    user_id: str,
    integration_id: str,
    account_id: str | None,
    primary_live: bool,
) -> str:
    """Resume the integration's paused workflows and todo watches; a failure raises so the job records it."""
    log.set(user_id=user_id, integration_id=integration_id)
    resumed = await resume_paused_work(user_id, integration_id, account_id, primary_live)
    log.set_ns("paused_work", workflows=resumed.workflows, todos=resumed.todos)
    return (
        f"resume_paused_work {integration_id}: {resumed.workflows} workflows, {resumed.todos} todos"
    )
