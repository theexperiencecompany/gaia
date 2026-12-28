"""How long each expiring table keeps a row, declared once, and the purge that enforces it.

Each is a (table, column, keep_for) row
of RETENTIONS, and purge_expired deletes everything older in one statement per row, run by the
purge_expired cron. A rule may narrow itself to some rows (the webhook claim that never got an
outcome), and a table may carry more than one rule.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, delete

from app.constants.briefing import PENDING_BRIEF_ITEM_RETENTION_SECONDS
from app.constants.browser import BROWSER_PROFILE_TTL_SECONDS
from app.constants.desk_buckets import EMAIL_VERDICT_TTL_SECONDS
from app.constants.hil import TOOL_READ_ONLY_VERDICT_TTL
from app.constants.notifications import NOTIFICATION_RETENTION
from app.constants.outbox import OUTBOX_DONE_RETENTION, OutboxStatus
from app.constants.payments import (
    CLAIMED_STATUS,
    CLAIMED_WEBHOOK_RETENTION,
    PROCESSED_WEBHOOK_RETENTION,
)
from app.constants.retention import BOT_SESSION_RETENTION, USAGE_RECORD_RETENTION
from app.constants.scouts import SIGNAL_MEMORY_RETENTION
from app.constants.timeline import TIMELINE_RETENTION
from app.constants.waits import WAIT_TTL_SECONDS
from app.db.postgresql import Base
from app.db.tables.automation import ToolReadOnlyVerdictRow, WaitRow
from app.db.tables.billing import ProcessedWebhookRow
from app.db.tables.briefings import EmailVerdictRow, PendingBriefItemRow, SignalMemoryRow
from app.db.tables.browser_sandbox import BrowserProfileRow
from app.db.tables.conversations import BotSessionRow
from app.db.tables.notifications import NotificationRow
from app.db.tables.outbox import OutboxRow
from app.db.tables.timeline import TimelineEntryRow
from app.db.tables.usage import UsageSnapshotRow
from app.db.unit_of_work import current_unit, unit_of_work


@dataclass(frozen=True)
class Retention:
    """Rows of table whose column is older than keep_for are deleted; only narrows the rule to some rows."""

    table: type[Base]
    column: str
    keep_for: timedelta
    only: ColumnElement[bool] | None = None


RETENTIONS: tuple[Retention, ...] = (
    Retention(BotSessionRow, "updated_at", BOT_SESSION_RETENTION),
    Retention(BrowserProfileRow, "updated_at", timedelta(seconds=BROWSER_PROFILE_TTL_SECONDS)),
    Retention(EmailVerdictRow, "created_at", timedelta(seconds=EMAIL_VERDICT_TTL_SECONDS)),
    Retention(NotificationRow, "created_at", NOTIFICATION_RETENTION),
    Retention(
        OutboxRow,
        "updated_at",
        OUTBOX_DONE_RETENTION,
        only=OutboxRow.status == OutboxStatus.DONE,
    ),
    Retention(
        PendingBriefItemRow, "created_at", timedelta(seconds=PENDING_BRIEF_ITEM_RETENTION_SECONDS)
    ),
    Retention(ProcessedWebhookRow, "processed_at", PROCESSED_WEBHOOK_RETENTION),
    Retention(
        ProcessedWebhookRow,
        "processed_at",
        CLAIMED_WEBHOOK_RETENTION,
        only=ProcessedWebhookRow.status == CLAIMED_STATUS,
    ),
    Retention(SignalMemoryRow, "last_seen", SIGNAL_MEMORY_RETENTION),
    Retention(TimelineEntryRow, "at", TIMELINE_RETENTION),
    Retention(ToolReadOnlyVerdictRow, "classified_at", TOOL_READ_ONLY_VERDICT_TTL),
    Retention(UsageSnapshotRow, "created_at", USAGE_RECORD_RETENTION),
    Retention(WaitRow, "created_at", timedelta(seconds=WAIT_TTL_SECONDS)),
)


async def purge_expired(now: datetime) -> dict[str, int]:
    """Delete every row past its table's retention at now; return the count per table.

    Each rule is its own transaction, so a large first purge of one table never holds the
    others' locks and one that fails stops no other; the failures are raised together at the end.
    """
    purged: dict[str, int] = {}
    failures: list[Exception] = []
    for rule in RETENTIONS:
        name = rule.table.__tablename__
        try:
            purged[name] = purged.get(name, 0) + await _purge(rule, now)
        except Exception as error:
            error.add_note(f"while purging {name} by {rule.column}")
            failures.append(error)
    if failures:
        raise ExceptionGroup(f"{len(failures)} retention rules failed", failures)
    return purged


@unit_of_work
async def _purge(rule: Retention, now: datetime) -> int:
    """Delete the rows rule holds past their retention at now; return how many went."""
    table = rule.table.__table__
    where = [table.c[rule.column] < now - rule.keep_for]
    if rule.only is not None:
        where.append(rule.only)
    result = await current_unit().execute(delete(rule.table).where(*where))
    # a DELETE always carries a rowcount, so the default is never read
    return int(getattr(result, "rowcount", 0))  # pragma: no mutate
