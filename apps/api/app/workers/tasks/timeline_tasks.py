"""The crons that keep the timeline true: dead and missed work every five minutes, old events folded nightly."""

from arq import cron
from arq.cron import CronJob

from app.constants.timeline import TIMELINE_FOLD_HOUR, TIMELINE_SWEEP_MINUTES
from app.db.timeline_rules import NotRecorded
from app.services.timeline.sweep import fold_unmatched_events, sweep_timeline
from app.workers.task_envelope import ArqJobContext, arq_task

_KEEPS_IT = NotRecorded("it keeps the timeline itself")


async def sweep_timeline_task(_ctx: ArqJobContext) -> str:
    """End what died and tell what was missed."""
    died, missed = await sweep_timeline()
    return f"died:{died} missed:{missed}"


async def fold_timeline_task(_ctx: ArqJobContext) -> str:
    """Fold old events that matched nothing."""
    return f"folded:{await fold_unmatched_events()}"


def timeline_crons() -> list[CronJob]:
    """Return the timeline's own crons."""
    return [
        cron(arq_task(sweep_timeline_task, timeline=_KEEPS_IT), minute=set(TIMELINE_SWEEP_MINUTES)),
        cron(arq_task(fold_timeline_task, timeline=_KEEPS_IT), hour=TIMELINE_FOLD_HOUR, minute=50),
    ]
