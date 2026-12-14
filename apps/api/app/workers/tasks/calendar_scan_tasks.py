"""Periodic SCAN reconciliation of per-event calendar todos against the live calendar."""

from app.services.calendar.scan import reconcile_all_calendar_todos
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import log


async def reconcile_calendar_events(_ctx: ArqJobContext) -> str:
    """Every 15 minutes: spawn what the polling trigger missed, refresh what changed."""
    summary = await reconcile_all_calendar_todos()
    log.set(
        calendar_scan={
            "users_scanned": summary.users_scanned,
            "spawned": summary.spawned,
            "updated": summary.updated,
            "completed": summary.completed,
            "users_skipped": summary.users_skipped,
        }
    )
    return (
        f"calendar scan complete (users {summary.users_scanned}, spawned {summary.spawned}, "
        f"updated {summary.updated}, completed {summary.completed}, "
        f"skipped {summary.users_skipped})"
    )
