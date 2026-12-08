"""Repository for the llm_calls table: one row per priced model call.

The permanent ledger of every priced LLM call, written from the one seam both metering routes
share (app.services.llm_metering._record). Answers which call, on what model, in which
conversation, under which agent, and is the one source of every per-day usage figure (the
activity heatmap, the percentile badge) as an aggregate over its rows. No prompt or completion
text is stored. Rows never expire: they are the durable spend and usage history.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, date as calendar_date, datetime, time
import re
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    ColumnElement,
    Double,
    Select,
    Subquery,
    func,
    literal,
    literal_column,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.general import EXECUTOR_THREAD_PREFIX, SPAWN_THREAD_PREFIX
from app.constants.llm import UNATTENDED_CHANNELS
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.usage import LLMCallRow
from app.models.llm_call_models import LLMCallDocument, LLMCallUpdate

# EXECUTOR_THREAD_PREFIX puts the conversation uuid at the TAIL, SPAWN_THREAD_PREFIX
# in the MIDDLE (it appends a tool-call id) — hence separate regexes; the executor
# one anchors at the end so the LAST "executor_" wins over a multi-part integration prefix.
_EXECUTOR_THREAD_RE = re.compile(
    rf"^(?:[^\s]*_)?{re.escape(EXECUTOR_THREAD_PREFIX)}(?P<conversation_id>[^_\s]+)$"
)
_SPAWN_THREAD_RE = re.compile(
    rf"^{re.escape(SPAWN_THREAD_PREFIX)}(?P<conversation_id>[^_\s]+)_\S+$"
)


class LaneThread(NamedTuple):
    """A checkpoint thread id split into its two queryable halves."""

    conversation_id: str | None
    lane_thread: str | None


def split_lane_thread(thread_id: str | None) -> LaneThread:
    """Split a checkpoint thread id into the bare conversation id and its lane wrapper.

    Returns lane_thread=None for a plain thread, and both as None when thread_id
    is empty. Unsplit, spawned-subagent threads would fragment one conversation
    into one id per tool call.
    """
    if not thread_id:
        return LaneThread(None, None)
    for pattern in (_EXECUTOR_THREAD_RE, _SPAWN_THREAD_RE):
        match = pattern.match(thread_id)
        if match is not None:
            return LaneThread(match.group("conversation_id"), thread_id)
    return LaneThread(thread_id, None)


class DailyUsage(BaseModel):
    """One UTC day of a user's charged usage: user requests and the tokens they burned."""

    model_config = ConfigDict(extra="forbid")

    date: calendar_date
    count: int
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    reasoning_tokens: int


_DailyUsageSelect = Select[tuple[str, calendar_date, int, int, int, int, int]]


def _utc_midnight(day: calendar_date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


def _utc_day() -> ColumnElement[calendar_date]:
    return func.date(func.timezone(literal_column("'UTC'"), LLMCallRow.created_at))


def _started_by_a_person() -> ColumnElement[bool]:
    return or_(LLMCallRow.channel.is_(None), LLMCallRow.channel.not_in(UNATTENDED_CHANNELS))


class LLMCallsRepository(PostgresRepository[LLMCallDocument, LLMCallUpdate]):
    table = LLMCallRow
    document_model = LLMCallDocument
    update_model = LLMCallUpdate
    uses_object_id = True

    async def insert_backfilled(self, docs: Sequence[LLMCallDocument]) -> int:
        """Insert reconstructed rows, skipping any whose backfill_key is already stored; returns how many landed.

        ON CONFLICT on the partial unique backfill_key index makes a re-run a no-op, row by row,
        so one duplicate never aborts the rest of the batch.
        """
        if not docs:
            return 0
        statement = (
            pg_insert(LLMCallRow)
            .values([self._insert_values(doc) for doc in docs])
            .on_conflict_do_nothing(
                index_elements=[LLMCallRow.backfill_key],
                index_where=LLMCallRow.backfill_key.is_not(None),
            )
            .returning(LLMCallRow.id)
        )
        return len(await self._scalars(statement))

    async def cost_since(self, user_id: str, since: datetime) -> float:
        """Return what one user's calls since since cost, charged and background alike."""
        [total] = await self._scalars(
            select(func.coalesce(func.sum(LLMCallRow.cost_usd), 0.0)).where(
                LLMCallRow.user_id == user_id, LLMCallRow.created_at >= since
            )
        )
        return float(str(total))

    async def daily_usage_since(self, user_id: str, since_day: calendar_date) -> list[DailyUsage]:
        """Return the user's charged usage per UTC day from since_day (inclusive) on, oldest first.

        A day's count is its distinct user requests (root_request_id, else the call itself), not
        its model calls, since one agent turn makes many calls, and only those a person started:
        workflow, todo and system runs are charged but never make the user active. Tokens count
        every charged call. Background work, not charged to the allowance, is left out.
        """
        daily = self._charged_daily(since_day).where(LLMCallRow.user_id == user_id).subquery()
        rows = await self._rows(select(daily).order_by(daily.c.day))
        return [
            DailyUsage(
                date=row["day"],
                count=row["count"],
                input_tokens=row["input_tokens"],
                output_tokens=row["output_tokens"],
                cached_tokens=row["cached_tokens"],
                reasoning_tokens=row["reasoning_tokens"],
            )
            for row in rows
        ]

    async def rank_thresholds(
        self, window_start: calendar_date, rank_fractions: Mapping[str, float]
    ) -> dict[str, float]:
        """Cross-user request-count thresholds at each top-X% RANK position since window_start.

        Reads, per fraction, the window total at rank ceil(fraction * n) from the top
        (percentile_disc over the totals sorted descending). Rank-based, not value-quantile, so
        one whale cannot skew it. Returns {} when the window has no usage.
        """
        if not rank_fractions:
            return {}
        totals = self._window_totals(window_start)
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
        """Every active user's summed daily request count since window_start, one pass."""
        totals = self._window_totals(window_start)
        rows = await self._rows(select(totals))
        return [(str(row["user_id"]), int(row["total"])) for row in rows]

    async def latest_active_days(self) -> dict[str, str]:
        """Every user's latest UTC day with a request they started, as YYYY-MM-DD."""
        rows = await self._rows(
            select(LLMCallRow.user_id, func.max(_utc_day()).label("day"))
            .where(
                LLMCallRow.charge_to_budget,
                LLMCallRow.user_id.is_not(None),
                _started_by_a_person(),
            )
            .group_by(LLMCallRow.user_id)
        )
        return {str(row["user_id"]): str(row["day"]) for row in rows}

    @staticmethod
    def _charged_daily(since_day: calendar_date) -> _DailyUsageSelect:
        """Per-user, per-UTC-day charged usage from since_day: the base of every figure above."""
        request = func.coalesce(LLMCallRow.root_request_id, LLMCallRow.id)
        return (
            select(
                LLMCallRow.user_id.label("user_id"),
                _utc_day().label("day"),
                func.count(request.distinct()).filter(_started_by_a_person()).label("count"),
                func.sum(LLMCallRow.input_tokens).label("input_tokens"),
                func.sum(LLMCallRow.output_tokens).label("output_tokens"),
                func.sum(LLMCallRow.cached_tokens).label("cached_tokens"),
                func.sum(LLMCallRow.reasoning_tokens).label("reasoning_tokens"),
            )
            .where(
                LLMCallRow.charge_to_budget,
                LLMCallRow.user_id.is_not(None),
                LLMCallRow.created_at >= _utc_midnight(since_day),
            )
            .group_by(LLMCallRow.user_id, _utc_day())
        )

    def _window_totals(self, window_start: calendar_date) -> Subquery:
        daily = self._charged_daily(window_start).subquery()
        return (
            select(daily.c.user_id, func.sum(daily.c.count).label("total"))
            .group_by(daily.c.user_id)
            .having(func.sum(daily.c.count) > 0)
            .subquery()
        )


llm_calls_repository = LLMCallsRepository()
