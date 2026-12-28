"""The cron that runs the outbox's due effects (app/services/outbox/drain.py)."""

from arq import cron
from arq.cron import CronJob

from app.constants.outbox import OUTBOX_DRAIN_SECONDS, OutboxOutcome
from app.db.timeline_rules import NotRecorded
from app.services.outbox.drain import drain_outbox
from app.workers.task_envelope import ArqJobContext, arq_task
from shared.py.wide_events import log


async def drain_outbox_task(_ctx: ArqJobContext) -> str:
    """Run one batch of due outbox effects and report how each attempt ended."""
    outcomes = await drain_outbox()
    counts = {outcome.value: outcomes[outcome] for outcome in OutboxOutcome}
    log.set(outbox=counts)
    return " ".join(f"{outcome}={count}" for outcome, count in counts.items())


def outbox_drain_cron() -> CronJob:
    """Return the drain, every few seconds: an owed effect runs within seconds of its commit."""
    return cron(
        arq_task(
            drain_outbox_task,
            timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
        ),
        second=set(OUTBOX_DRAIN_SECONDS),
    )
