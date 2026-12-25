"""Repository for daily_product_totals: each finished day counted once from the live tables.

Every count is one INSERT ... SELECT, so no user id ever leaves Postgres. A day already counted is
left alone: an account erased since would only make it smaller.
"""

from collections.abc import Iterable
from datetime import date, datetime, timedelta

from sqlalchemy import (
    ColumnElement,
    Select,
    case,
    distinct,
    exists,
    func,
    literal,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import InstrumentedAttribute

from app.constants.product_totals import EVERY_SURFACE, ProductMetric
from app.db.postgresql import Base
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.automation import WorkflowExecutionRow
from app.db.tables.billing import SubscriptionRow
from app.db.tables.briefings import BriefingRow
from app.db.tables.conversations import ConversationEntryRow, ConversationRow
from app.db.tables.identity import UserRow
from app.db.tables.product_totals import DailyProductTotalRow
from app.db.typed_sql import typed_sql
from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import EntryKind
from app.models.payment_models import PlanType, SubscriptionStatus
from app.models.product_total_models import DailyProductTotal, DailyProductTotalUpdate
from app.utils.timezone import utc_midnight

#: A total's day, metric, plan, surface and count.
_Total = Select[tuple[date, str, str, str, int]]
_COLUMNS = ("day", "metric", "plan", "surface", "count")


def _plan(owner: InstrumentedAttribute[str]) -> ColumnElement[str]:
    """Return the owner's plan as it is now: a night's run is hours from the day it counts."""
    subscribed = exists().where(
        SubscriptionRow.user_id == owner,
        SubscriptionRow.status == SubscriptionStatus.ACTIVE.value,
    )
    return typed_sql(
        case((subscribed, literal(PlanType.PRO.value)), else_=literal(PlanType.FREE.value))
    )


class DailyProductTotalsRepository(PostgresRepository[DailyProductTotal, DailyProductTotalUpdate]):
    table = DailyProductTotalRow
    document_model = DailyProductTotal
    update_model = DailyProductTotalUpdate
    uses_object_id = False
    identity_field = "day"

    async def counted_days(self, days: Iterable[date]) -> set[date]:
        """Return which of days already hold totals."""
        found = await self._scalars(
            select(DailyProductTotalRow.day)
            .where(DailyProductTotalRow.day.in_(list(days)))
            .distinct()
        )
        return {day for day in found if isinstance(day, date)}

    @unit_of_work
    async def count_day(self, day: date) -> int:
        """Count every metric of one UTC day, all or none; return how many totals were written."""
        start = utc_midnight(day)
        end = start + timedelta(days=1)
        return sum(
            [
                await self._rowcount(
                    pg_insert(DailyProductTotalRow)
                    .from_select(_COLUMNS, counted)
                    .on_conflict_do_nothing()
                )
                for counted in _counts(day, start, end)
            ]
        )


def _counts(day: date, start: datetime, end: datetime) -> list[_Total]:
    sent = (
        ConversationEntryRow.kind == EntryKind.USER_MESSAGE.value,
        ConversationEntryRow.at >= start,
        ConversationEntryRow.at < end,
    )
    return [
        _total(day, ProductMetric.SIGNUPS, UserRow, UserRow.id, func.count()).where(
            UserRow.created_at >= start, UserRow.created_at < end
        ),
        _total(
            day,
            ProductMetric.MESSAGES,
            ConversationEntryRow,
            ConversationEntryRow.user_id,
            func.count(),
            by_surface=True,
        )
        .join(ConversationRow)
        .where(*sent),
        _total(
            day,
            ProductMetric.ACTIVE_USERS,
            ConversationEntryRow,
            ConversationEntryRow.user_id,
            func.count(distinct(ConversationEntryRow.user_id)),
        ).where(*sent),
        _total(
            day,
            ProductMetric.WORKFLOW_RUNS,
            WorkflowExecutionRow,
            WorkflowExecutionRow.user_id,
            func.count(),
        ).where(WorkflowExecutionRow.started_at >= start, WorkflowExecutionRow.started_at < end),
        _total(day, ProductMetric.BRIEFS, BriefingRow, BriefingRow.user_id, func.count()).where(
            BriefingRow.created_at >= start, BriefingRow.created_at < end
        ),
    ]


def _total(
    day: date,
    metric: ProductMetric,
    source: type[Base],
    owner: InstrumentedAttribute[str],
    counted: ColumnElement[int],
    *,
    by_surface: bool = False,
) -> _Total:
    """Select one metric's rows of a day from the owner's table: per plan, and per surface when asked."""
    # Labelled, so GROUP BY repeats it by name: written out twice, its parameters would differ.
    plan = _plan(owner).label(None)
    surface = ConversationRow.source if by_surface else literal(EVERY_SURFACE)
    return (
        select(
            literal(day),
            literal(metric.value),
            plan,
            surface,
            counted,
        )
        .select_from(source)
        .group_by(plan, *([ConversationRow.source] if by_surface else []))
    )


daily_product_totals_repository = DailyProductTotalsRepository()
