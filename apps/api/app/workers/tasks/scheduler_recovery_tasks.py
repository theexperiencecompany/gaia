"""Periodic recovery scan for scheduled tasks (workflows + reminders) and queued asks."""

from app.db.repositories.waits import wait_repository
from app.services.hil.notify import schedule_ask_batch
from app.services.reminder_service import reminder_scheduler
from app.services.workflow.scheduler import workflow_scheduler
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def rescan_pending_scheduled_tasks(_ctx: ArqJobContext) -> str:
    """Re-enqueue any SCHEDULED task that is due but whose ARQ job was lost.

    Re-enqueueing is idempotent via the deterministic _job_id. Reaps workflows AND reminders
    wedged in EXECUTING, and re-schedules the ask batch of users whose queued asks lost theirs.
    """
    reaped = await workflow_scheduler.reap_stale_executing()
    reaped += await reminder_scheduler.reap_stale_executing()
    await workflow_scheduler.scan_and_schedule_pending_tasks()
    await reminder_scheduler.scan_and_schedule_pending_tasks()
    untold = await wait_repository.users_with_untold_asks()
    for user_id in untold:
        await schedule_ask_batch(user_id)
    log.set(reaped_stale_executing=reaped, users_with_untold_asks=len(untold))
    return f"rescan_pending_scheduled_tasks complete (reaped {reaped} stale executing)"
