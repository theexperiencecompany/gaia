"""The cron that sends started broadcasts a little at a time (app/services/broadcasts/sending.py)."""

from arq import cron
from arq.cron import CronJob

from app.db.timeline_rules import NotRecorded
from app.services.broadcasts.sending import run_broadcasts
from app.workers.task_envelope import ArqJobContext, arq_task


async def run_broadcasts_task(_ctx: ArqJobContext) -> str:
    """Owe the next emails of every broadcast that is sending."""
    return f"broadcasts: {await run_broadcasts()} people settled"


def broadcasts_cron() -> CronJob:
    """Return the run, once a minute: a pause is felt within one."""
    return cron(
        arq_task(
            run_broadcasts_task,
            timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
        ),
        second=30,
    )
