"""Repository for the usage_daily table: durable per-day usage rollups.

One row per user per UTC day (UNIQUE (user_id, date)), incremented by an upsert on every metered
action. Backs the activity heatmap, the percentile badge, and the durable cost history
(cost/*_tokens mirror the charged Redis budget windows; aux_cost/aux_*_tokens are un-charged
background COGS, see app.services.usage_activity.record_cost). The token counts ride alongside
their cost in the same write so a mispriced call can be re-derived from the raw usage after the
fact, instead of only the (possibly wrong) dollar amount surviving.
"""

from collections.abc import Mapping
from datetime import date as calendar_date, datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Double, func, literal, select, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.usage import UsageDailyRow
from app.models.document_models import UserScopedDocument
from shared.py.ids import new_object_id


class UsageDailyDocument(UserScopedDocument):
    """One user's rollup row for one UTC day."""

    date: calendar_date
    count: int = 0
    cost: float = 0.0
    aux_cost: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    aux_input_tokens: int = 0
    aux_output_tokens: int = 0
    aux_cached_tokens: int = 0
    aux_reasoning_tokens: int = 0
    # What the provider actually billed, reconstructed by scripts/backfill_true_cost.py.
    # Absent (not 0.0) on any row the backfill hasn't reached yet — a missing
    # reconstruction is not "$0 spent".
    cost_actual: float | None = None
    aux_cost_actual: float | None = None
    cost_actual_coverage: float | None = None
    cost_actual_provider_mix: dict[str, float] | None = None
    cost_actual_at: datetime | None = None


class TrueCostActuals(BaseModel):
    """One user-day's reconstructed provider spend, as written by the backfill."""

    model_config = ConfigDict(extra="forbid")

    cost_actual: float
    aux_cost_actual: float
    coverage: float
    provider_mix: dict[str, float]
    at: datetime


class UsageDailyIncrement(BaseModel):
    """One metered action's contribution to a rollup row.

    The charged and auxiliary halves of the row hold the same six counters
    under different names, so they are one shape plus a flag at
    :meth:`UsageDailyRepository.increment` rather than twelve parallel
    arguments that have to be kept in step by hand.
    """

    model_config = ConfigDict(extra="forbid")

    count: int = 0
    cost: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0


class UsageDailyUpdate(BaseModel):
    """Typed ``$set`` fields for a rollup row; nothing is typed-settable since rollups move via ``$inc``."""

    model_config = ConfigDict(extra="forbid")


class UsageDailyRepository(UserScopedPostgresRepository[UsageDailyDocument, UsageDailyUpdate]):
    table = UsageDailyRow
    document_model = UsageDailyDocument
    update_model = UsageDailyUpdate
    uses_object_id = True

    async def increment(
        self, user_id: str, day: calendar_date, delta: UsageDailyIncrement, *, charged: bool = True
    ) -> None:
        """Add delta to the user's rollup row for day (UTC), creating the row on first use.

        charged=False books spend/tokens under the aux_* columns instead, so the charged columns
        stay an exact mirror of the Redis budget windows. The action count is never split: the
        heatmap counts actions, not dollars. One INSERT ... ON CONFLICT (user_id, date) DO
        UPDATE, so racing increments of one day both land.
        """
        prefix = "" if charged else "aux_"
        amounts: dict[str, int | float] = {
            column: amount
            for column, amount in (
                ("count", delta.count),
                (f"{prefix}cost", delta.cost),
                (f"{prefix}input_tokens", delta.input_tokens),
                (f"{prefix}output_tokens", delta.output_tokens),
                (f"{prefix}cached_tokens", delta.cached_tokens),
                (f"{prefix}reasoning_tokens", delta.reasoning_tokens),
            )
            if amount
        }
        if not amounts:
            return
        statement = pg_insert(UsageDailyRow).values(
            id=new_object_id(), user_id=user_id, date=day, **amounts
        )
        added = {column: self._column(column) + statement.excluded[column] for column in amounts}
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[UsageDailyRow.user_id, UsageDailyRow.date],
                set_={**added, "updated_at": func.now()},
            )
        )

    async def apply_true_cost(
        self, user_id: str, date: calendar_date, actuals: TrueCostActuals
    ) -> bool:
        """Stamp the reconstructed provider spend onto an EXISTING rollup row.

        Never touches cost/aux_cost, since budget enforcement already acted on those; the
        actuals land in their own columns instead. No upsert: a user-day with no rollup row
        was never metered, and inventing one would fabricate usage history.
        """
        matched = await self._rowcount(
            sql_update(UsageDailyRow)
            .where(UsageDailyRow.user_id == user_id, UsageDailyRow.date == date)
            .values(
                cost_actual=actuals.cost_actual,
                aux_cost_actual=actuals.aux_cost_actual,
                cost_actual_coverage=actuals.coverage,
                cost_actual_provider_mix=actuals.provider_mix,
                cost_actual_at=actuals.at,
            )
        )
        return matched > 0

    async def counts_since(
        self, user_id: str, since_day: calendar_date
    ) -> dict[calendar_date, int]:
        """Return the user's per-day action counts from since_day (inclusive) on."""
        rows = await self.rollups_since(user_id, since_day)
        return {row.date: row.count for row in rows}

    async def rollups_since(
        self, user_id: str, since_day: calendar_date
    ) -> list[UsageDailyDocument]:
        """Return the user's full rollup rows from since_day (inclusive) on, oldest first."""
        return await self._find(
            UsageDailyRow.user_id == user_id, UsageDailyRow.date >= since_day, sort=[("date", 1)]
        )

    async def rank_thresholds(
        self, window_start: calendar_date, rank_fractions: Mapping[str, float]
    ) -> dict[str, float]:
        """Cross-user activity thresholds at each top-X% RANK position.

        Sums each user's window total, then reads, per fraction, the total at rank
        ceil(fraction * n) from the top (the first): percentile_disc over the totals sorted
        descending. Rank-based, not value-quantile, so one whale cannot skew it. Returns {}
        when the window has no rows.
        """
        if not rank_fractions:
            return {}
        totals = (
            select(func.sum(UsageDailyRow.count).label("total"))
            .where(UsageDailyRow.date >= window_start)
            .group_by(UsageDailyRow.user_id)
            .subquery()
        )
        thresholds = [
            func.percentile_disc(literal(fraction, Double))
            .within_group(totals.c.total.desc())
            .label(key)
            for key, fraction in rank_fractions.items()
        ]
        [row] = await self._rows(select(func.count().label("users"), *thresholds))
        if not row["users"]:
            return {}
        return {key: float(row[key]) for key in rank_fractions}

    async def user_window_totals(self, window_start: calendar_date) -> list[tuple[str, int]]:
        """Every user's summed action count since window_start, one pass."""
        rows = await self._rows(
            select(UsageDailyRow.user_id, func.sum(UsageDailyRow.count).label("total"))
            .where(UsageDailyRow.date >= window_start)
            .group_by(UsageDailyRow.user_id)
        )
        return [(str(row["user_id"]), int(row["total"])) for row in rows]

    async def latest_active_days(self) -> dict[str, str]:
        """Every user's latest day with a metered action (count > 0), as YYYY-MM-DD."""
        rows = await self._rows(
            select(UsageDailyRow.user_id, func.max(UsageDailyRow.date).label("day"))
            .where(UsageDailyRow.count > 0)
            .group_by(UsageDailyRow.user_id)
        )
        return {str(row["user_id"]): str(row["day"]) for row in rows}

    async def delete_all_for_user(self, user_id: str) -> int:
        """Drop every rollup row of one user; returns the count.

        The local usage seed's way to start from a clean history. Nothing in the product calls
        this: rollups are durable money history.
        """
        return await self._delete_where(UsageDailyRow.user_id == user_id)


usage_daily_repository = UsageDailyRepository()
