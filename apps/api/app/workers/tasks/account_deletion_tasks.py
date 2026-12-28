"""The cron that erases the accounts whose 14 days are over (app/services/account_deletion/job.py)."""

from arq import cron
from arq.cron import CronJob

from app.constants.account_deletion import ERASE_MINUTE
from app.db.timeline_rules import NotRecorded
from app.services.account_deletion.job import erase_due_accounts
from app.services.account_deletion.metrics import ErasureOutcome
from app.workers.task_envelope import ArqJobContext, arq_task
from shared.py.wide_events import log


async def erase_deleted_accounts(_ctx: ArqJobContext) -> str:
    """Erase every account past its date and report how each run ended."""
    outcomes = await erase_due_accounts()
    counts = {outcome.value: outcomes[outcome] for outcome in ErasureOutcome}
    log.set(account_erasure=counts)
    return " ".join(f"{outcome}={count}" for outcome, count in counts.items())


def account_erasure_cron() -> CronJob:
    """Return the erasure run, hourly and off the other sweeps' minutes."""
    return cron(
        arq_task(
            erase_deleted_accounts,
            timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
        ),
        minute=ERASE_MINUTE,
    )
