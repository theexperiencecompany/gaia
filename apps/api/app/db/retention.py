"""How long each expiring table keeps a row, declared once, and the purge that enforces it.

Each is a (table, column, keep_for) row
of RETENTIONS, and purge_expired deletes everything older in one statement per row, run by the
purge_expired cron. A rule may empty one column instead and keep the row. A rule may narrow itself to some rows (the webhook claim that never got an
outcome), and a table may carry more than one rule.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, delete, update

from app.constants.briefing import PENDING_BRIEF_ITEM_RETENTION_SECONDS
from app.constants.browser import BROWSER_PROFILE_TTL_SECONDS
from app.constants.desk_buckets import EMAIL_VERDICT_TTL_SECONDS
from app.constants.hil import TOOL_READ_ONLY_VERDICT_TTL
from app.constants.mail_groups import SORTED_KEPT
from app.constants.notifications import NOTIFICATION_RETENTION
from app.constants.outbox import OUTBOX_DONE_RETENTION, OutboxStatus
from app.constants.payments import (
    CLAIMED_STATUS,
    CLAIMED_WEBHOOK_RETENTION,
    PROCESSED_WEBHOOK_RETENTION,
)
from app.constants.retention import BOT_SESSION_RETENTION, USAGE_RECORD_RETENTION
from app.constants.scouts import SIGNAL_MEMORY_RETENTION
from app.constants.task_work import DESK_SENDER_KEPT_DAYS
from app.constants.tasks import (
    TASK_EVENT_RETENTION,
    TASK_RUN_TRACE_RETENTION,
)
from app.constants.waits import WAIT_TTL_SECONDS, WaiterKind
from app.db.postgresql import Base
from app.db.tables.automation import ToolReadOnlyVerdictRow, WaitRow
from app.db.tables.billing import ProcessedWebhookRow
from app.db.tables.briefings import (
    EmailVerdictRow,
    MailSenderRow,
    PendingBriefItemRow,
    SignalMemoryRow,
)
from app.db.tables.browser_sandbox import BrowserProfileRow
from app.db.tables.conversations import BotSessionRow
from app.db.tables.mail import SortedMailRow
from app.db.tables.notifications import NotificationRow
from app.db.tables.outbox import OutboxRow
from app.db.tables.tasks import HAS_TRACE, TaskEventRow, TaskRunRow
from app.db.tables.usage import UsageSnapshotRow
from app.db.unit_of_work import current_unit, unit_of_work


@dataclass(frozen=True)
class Retention:
    """Rows of table whose column is older than keep_for are deleted; only narrows the rule to some rows.

    With empties set, the row stays and just that column goes back to an empty list.
    """

    table: type[Base]
    column: str
    keep_for: timedelta
    only: ColumnElement[bool] | None = None
    empties: str | None = None


RETENTIONS: tuple[Retention, ...] = (
    Retention(BotSessionRow, "updated_at", BOT_SESSION_RETENTION),
    Retention(BrowserProfileRow, "updated_at", timedelta(seconds=BROWSER_PROFILE_TTL_SECONDS)),
    Retention(EmailVerdictRow, "created_at", timedelta(seconds=EMAIL_VERDICT_TTL_SECONDS)),
    Retention(MailSenderRow, "updated_at", timedelta(days=DESK_SENDER_KEPT_DAYS)),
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
    Retention(SortedMailRow, "created_at", SORTED_KEPT),
    Retention(TaskEventRow, "handled_at", TASK_EVENT_RETENTION),
    Retention(
        TaskRunRow,
        "completed_at",
        TASK_RUN_TRACE_RETENTION,
        only=HAS_TRACE,
        empties="trace",
    ),
    Retention(ToolReadOnlyVerdictRow, "classified_at", TOOL_READ_ONLY_VERDICT_TTL),
    Retention(UsageSnapshotRow, "created_at", USAGE_RECORD_RETENTION),
    # A task's stay with it until they are met or it is over.
    Retention(
        WaitRow,
        "created_at",
        timedelta(seconds=WAIT_TTL_SECONDS),
        only=WaitRow.waiter == WaiterKind.CHAT.value,
    ),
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
    """Delete or empty the rows rule holds past their retention at now; return how many."""
    table = rule.table.__table__
    where = [table.c[rule.column] < now - rule.keep_for]
    if rule.only is not None:
        where.append(rule.only)
    expire = (
        delete(rule.table)
        if rule.empties is None
        else update(rule.table).values({rule.empties: []})
    )
    result = await current_unit().execute(expire.where(*where))
    # a DELETE or UPDATE always carries a rowcount, so the default is never read
    return int(getattr(result, "rowcount", 0))  # pragma: no mutate
