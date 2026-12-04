"""The cron that deletes rows past their table's retention (app/db/retention.py)."""

from datetime import UTC, datetime

from app.constants.log_tags import LogTag
from app.db.retention import purge_expired
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def purge_expired_rows(_ctx: ArqJobContext) -> str:
    """Delete every expired row of every table with a retention, and report the counts."""
    purged = await purge_expired(datetime.now(UTC))
    log.set(purge_expired=purged)
    log.info(f"{LogTag.WORKER} expired rows purged", **purged)
    return " ".join(f"{table}={count}" for table, count in purged.items())
