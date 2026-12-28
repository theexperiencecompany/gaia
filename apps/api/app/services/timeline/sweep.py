"""What no running code can write: work that died, runs that never started, and old events folded to a count."""

from datetime import UTC, datetime

from app.constants.timeline import (
    MISSED_AFTER,
    TIMELINE_SWEEP_BATCH,
    TIMELINE_SWEEP_GRACE,
    UNMATCHED_EVENT_RETENTION,
)
from app.db.repositories.timeline_entries import timeline_entries_repository
from shared.py.wide_events import log


async def sweep_timeline() -> tuple[int, int]:
    """End what should have ended, and tell what should have started; return how many of each."""
    now = datetime.now(UTC)
    died = await timeline_entries_repository.end_overdue(
        now - TIMELINE_SWEEP_GRACE, TIMELINE_SWEEP_BATCH
    )
    missed = await timeline_entries_repository.note_missed(now - MISSED_AFTER, now)
    for entry in died:
        log.warning("timeline: work never ended", what=entry.what, key=entry.key, tries=entry.tries)
    log.set_ns("timeline", died=len(died), missed=missed)
    return len(died), missed


async def fold_unmatched_events() -> int:
    """Turn app events that matched nothing into one count a day once they are old."""
    return await timeline_entries_repository.fold_unmatched(
        datetime.now(UTC) - UNMATCHED_EVENT_RETENTION
    )
