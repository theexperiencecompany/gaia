"""The nightly cron that counts each finished day into daily_product_totals."""

from datetime import UTC, datetime, timedelta

from arq import cron
from arq.cron import CronJob

from app.constants.product_totals import TOTALS_CATCH_UP_DAYS, TOTALS_HOUR, TOTALS_MINUTE
from app.db.repositories.daily_product_totals import daily_product_totals_repository
from app.db.timeline_rules import NotRecorded
from app.workers.task_envelope import ArqJobContext, arq_task
from shared.py.wide_events import log


async def count_product_totals(_ctx: ArqJobContext) -> str:
    """Count yesterday, and any day of the last week a missed night left uncounted."""
    today = datetime.now(UTC).date()
    finished = [today - timedelta(days=ago) for ago in range(TOTALS_CATCH_UP_DAYS, 0, -1)]
    counted = await daily_product_totals_repository.counted_days(finished)
    written = {
        day.isoformat(): await daily_product_totals_repository.count_day(day)
        for day in finished
        if day not in counted
    }
    log.set(product_totals=written)
    return " ".join(f"{day}={rows}" for day, rows in written.items()) or "nothing to count"


def product_totals_cron() -> CronJob:
    """Return the nightly count, after every timezone's day before has mostly landed."""
    return cron(
        arq_task(
            count_product_totals,
            timeline=NotRecorded("upkeep; what it changes for a user is recorded where it changes"),
        ),
        hour=TOTALS_HOUR,
        minute=TOTALS_MINUTE,
    )
