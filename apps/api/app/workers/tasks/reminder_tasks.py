"""Reminder-related ARQ tasks."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from app.constants.log_tags import LogTag
from app.constants.timeline import Why
from app.db.repositories.reminders import reminder_repository
from app.models.scheduler_models import TaskOutcome
from app.models.timeline_models import Outcome, done, failed, nothing, refused
from app.services.reminder_service import reminder_scheduler
from app.utils.occurrence import parse_occurrence_stamp
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.wide_events import log


async def process_reminder(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    reminder_id: str,
    scheduled_for: int | None = None,
) -> Outcome:
    """Fire the reminder when its occurrence is still due.

    scheduled_for pins the claim to one occurrence so a sibling pod's stale job
    can't fire the next one early. Jobs enqueued before the stamp existed pass
    None and claim on status alone, so a deploy never strands them.
    """
    log.set(reminder_id=reminder_id, scheduled_for=scheduled_for)
    log.info(f"{LogTag.WORKER} Processing reminder task", reminder_id=reminder_id)
    # A fire is the schedule's work, whoever armed it.
    with analytics_context(worker_context(Trigger.SCHEDULE)):
        fired = await reminder_scheduler.process_task_execution(
            reminder_id, parse_occurrence_stamp(scheduled_for, reminder_id)
        )
    log.info(
        f"{LogTag.WORKER} Reminder processed", reminder_id=reminder_id, outcome=fired.outcome.value
    )
    match fired.outcome:
        case TaskOutcome.EXECUTED:
            return done()
        case TaskOutcome.FAILED:
            return failed(Why.OUR_ERROR, fired.message)
        case TaskOutcome.ENTITLEMENT_BLOCKED:
            return refused(Why.NO_PLAN)
        case TaskOutcome.OWNER_LEAVING:
            return refused(Why.ACCOUNT_LEAVING)
        case TaskOutcome.NOT_CLAIMED:
            return nothing(Why.ALREADY_HANDLED)


async def cleanup_expired_reminders(ctx: Mapping[str, object]) -> str:  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    """Delete reminders finished more than 30 days ago; return a result message."""
    log.info(f"{LogTag.WORKER} Running cleanup of expired reminders")
    cutoff_date = datetime.now(UTC) - timedelta(days=30)

    deleted = await reminder_repository.delete_finished_before(cutoff_date)
    log.set(reminders_deleted=deleted)
    log.info(f"{LogTag.WORKER} Cleaned up expired reminders", deleted_count=deleted)
    return f"Cleaned up {deleted} expired reminders"
