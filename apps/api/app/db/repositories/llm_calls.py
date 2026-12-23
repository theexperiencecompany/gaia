"""Repository for the llm_calls table: one row per priced model call.

The permanent ledger of every priced LLM call, written from the one seam both metering routes
share (app.services.llm_metering._record). Answers which call, on what model, in which
conversation, under which agent, and is the one source of every per-day usage figure (the
activity heatmap, the percentile badge) as an aggregate over its rows. No prompt or completion
text is stored. Rows never expire: they are the durable spend and usage history.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date as calendar_date, datetime, time, timedelta
import re
from typing import NamedTuple, override

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    ColumnClause,
    ColumnElement,
    Date,
    Integer,
    Numeric,
    Select,
    Subquery,
    Text,
    column,
    func,
    literal,
    literal_column,
    or_,
    select,
    update,
    values,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import InstrumentedAttribute

from app.constants.general import EXECUTOR_THREAD_PREFIX, SPAWN_THREAD_PREFIX
from app.constants.llm import UNATTENDED_CHANNELS
from app.db.live_parents import live_parents
from app.db.repositories.postgres_base import ASCENDING, PostgresRepository
from app.db.tables.automation import WorkflowExecutionRow, WorkflowRow
from app.db.tables.conversations import ConversationRow
from app.db.tables.usage import LLMCallRow
from app.db.typed_sql import typed_sql
from app.db.unit_of_work import unit_of_work
from app.models.llm_call_models import LLMCallDocument, LLMCallUpdate, Repricing
from app.utils.timezone import Timezone

# EXECUTOR_THREAD_PREFIX puts the conversation uuid at the TAIL, SPAWN_THREAD_PREFIX
# in the MIDDLE (it appends a tool-call id) — hence separate regexes; the executor
# one anchors at the end so the LAST "executor_" wins over a multi-part integration prefix.
_EXECUTOR_THREAD_RE = re.compile(
    rf"^(?:[^\s]*_)?{re.escape(EXECUTOR_THREAD_PREFIX)}(?P<conversation_id>[^_\s]+)$"
)
_SPAWN_THREAD_RE = re.compile(
    rf"^{re.escape(SPAWN_THREAD_PREFIX)}(?P<conversation_id>[^_\s]+)_\S+$"
)


_Owner = InstrumentedAttribute[str] | InstrumentedAttribute[str | None]

#: Each run id a call can name, with the key and owner of the row it names.
_RUN_PARENTS: tuple[tuple[str, InstrumentedAttribute[str], _Owner], ...] = (
    ("conversation_id", ConversationRow.conversation_id, ConversationRow.user_id),
    ("workflow_id", WorkflowRow.id, WorkflowRow.user_id),
    ("workflow_execution_id", WorkflowExecutionRow.execution_id, WorkflowExecutionRow.user_id),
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


class _LedgerPast(BaseModel):
    """When the first call was made, and the first one the recorder wrote."""

    first: datetime | None
    recorded: datetime


_UTC_ZONE: ColumnClause[str] = literal_column("'UTC'")
_DailyUsageSelect = Select[tuple[str, calendar_date, int, int, int, int, int]]


def _utc_day() -> ColumnElement[calendar_date]:
    return typed_sql(func.date(func.timezone(_UTC_ZONE, LLMCallRow.created_at)))


def _local_midnight(day: calendar_date, zone: Timezone) -> datetime:
    return datetime.combine(day, time.min, tzinfo=zone.tzinfo)


def _zone_argument(zone: Timezone) -> str | timedelta:
    """Pass a fixed offset to Postgres's timezone() as an interval, since it reads '+05:30' text as west of UTC."""
    offset = zone.tzinfo.utcoffset(None)
    return zone.value if offset is None else offset


def _started_by_a_person() -> ColumnElement[bool]:
    return or_(LLMCallRow.channel.is_(None), LLMCallRow.channel.not_in(UNATTENDED_CHANNELS))


class LLMCallsRepository(PostgresRepository[LLMCallDocument, LLMCallUpdate]):
    table = LLMCallRow
    document_model = LLMCallDocument
    update_model = LLMCallUpdate
    uses_object_id = True

    @unit_of_work
    @override
    async def create(self, doc: LLMCallDocument) -> LLMCallDocument:
        """Insert one call; a run id naming no live row of the call's user is stored as NULL."""
        [kept] = await self._clear_gone_runs([doc])
        return await self._insert(kept)

    @unit_of_work
    async def insert_backfilled(self, docs: Sequence[LLMCallDocument]) -> int:
        """Insert reconstructed rows, skipping any whose backfill_key is already stored; returns how many landed.

        ON CONFLICT on the partial unique backfill_key index makes a re-run a no-op, row by row,
        so one duplicate never aborts the rest of the batch.
        """
        if not docs:
            return 0
        # pragma: no mutate start — backfill_key is the only unique key a fresh id can conflict on
        statement = (
            pg_insert(LLMCallRow)
            .values([self._insert_values(doc) for doc in await self._clear_gone_runs(docs)])
            .on_conflict_do_nothing(
                index_elements=[LLMCallRow.backfill_key],
                index_where=LLMCallRow.backfill_key.is_not(None),
            )
        )
        # pragma: no mutate end
        return await self._rowcount(statement)

    async def before_recorder(self) -> tuple[datetime, datetime] | None:
        """Return when the ledger's first call was made and when the recorder's was, or now before it has any.

        Only the recorder names a call's job. None when the ledger holds no older call.
        """
        made_first = func.min(LLMCallRow.created_at)
        recorded_first = func.coalesce(made_first.filter(LLMCallRow.job.is_not(None)), func.now())
        [row] = await self._rows(
            select(made_first.label("first"), recorded_first.label("recorded"))
        )
        past = _LedgerPast.model_validate(dict(row))
        if past.first is None or past.first >= past.recorded:
            return None
        return past.first, past.recorded

    async def made_between(self, start: datetime, end: datetime) -> list[LLMCallDocument]:
        """Return every user's calls from start until end, oldest first."""
        return await self._find(
            LLMCallRow.created_at >= start,
            LLMCallRow.created_at < end,
            sort=[("created_at", ASCENDING)],
        )

    @unit_of_work
    async def reprice(self, prices: Sequence[Repricing]) -> int:
        """Correct the price of stored calls; returns how many were."""
        if not prices:
            return 0
        corrected = values(
            column("id", Text), column("cost_usd", Numeric), column("cache_write_tokens", Integer)
        )
        corrected = corrected.data(
            [(price.id, price.cost_usd, price.cache_write_tokens) for price in prices]
        ).alias("corrected")
        return await self._rowcount(
            update(LLMCallRow)
            .where(LLMCallRow.id == corrected.c.id)
            .values(
                cost_usd=corrected.c.cost_usd,
                cache_write_tokens=corrected.c.cache_write_tokens,
                cost_source="table",
            )
        )

    async def _clear_gone_runs(self, docs: Sequence[LLMCallDocument]) -> list[LLMCallDocument]:
        """Clear each run id naming no live row of its call's user; the live ones stay locked until commit.

        A chat deleted while its call ran is gone, and a brief scout's thread was never a conversation.
        """
        cleared: list[dict[str, None]] = [{} for _ in docs]
        for field, key, owner in _RUN_PARENTS:
            named: defaultdict[str, set[str]] = defaultdict(set)
            for doc in docs:
                run_id = getattr(doc, field)
                if run_id is not None and doc.user_id is not None:
                    named[doc.user_id].add(run_id)
            live = {
                (user_id, found)
                for user_id, run_ids in named.items()
                for found in await self._scalars(live_parents(key, owner, user_id, run_ids))
            }
            for index, doc in enumerate(docs):
                run_id = getattr(doc, field)
                if run_id is not None and (doc.user_id, run_id) not in live:
                    cleared[index][field] = None
        return [doc.model_copy(update=cleared[index]) for index, doc in enumerate(docs)]

    async def cost_since(self, user_id: str, since: datetime) -> float:
        """Return what one user's calls since since cost, charged and background alike."""
        [total] = await self._scalars(
            select(func.coalesce(func.sum(LLMCallRow.cost_usd), 0.0)).where(
                LLMCallRow.user_id == user_id, LLMCallRow.created_at >= since
            )
        )
        return float(str(total))

    async def daily_usage_since(
        self, user_id: str, since_day: calendar_date, zone: Timezone
    ) -> list[DailyUsage]:
        """Return the user's charged usage per day in zone from since_day (inclusive) on, oldest first.

        A day's count is its distinct user requests (root_request_id, else the call itself), not
        its model calls, since one agent turn makes many calls, and only those a person started:
        workflow, todo and system runs are charged but never make the user active. Tokens count
        every charged call. Background work, not charged to the allowance, is left out.
        """
        daily = self._charged_daily(since_day, zone).where(LLMCallRow.user_id == user_id).subquery()
        # pragma: no mutate start — the distinct count groups on sorted input, so days already arrive in order
        rows = await self._rows(select(daily).order_by(daily.c.day))
        # pragma: no mutate end
        return [
            DailyUsage(
                date=row[daily.c.day],
                count=row[daily.c.count],
                input_tokens=row[daily.c.input_tokens],
                output_tokens=row[daily.c.output_tokens],
                cached_tokens=row[daily.c.cached_tokens],
                reasoning_tokens=row[daily.c.reasoning_tokens],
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
            func.percentile_disc(literal(fraction)).within_group(totals.c.total.desc()).label(key)
            for key, fraction in rank_fractions.items()
        ]
        # pragma: no mutate start — the count is read back through the label object, not its name
        users = func.count().label("users")
        # pragma: no mutate end
        [row] = await self._rows(select(users, *thresholds))
        if not row[users]:
            return {}
        return {key: float(row[key]) for key in rank_fractions}

    async def user_window_totals(self, window_start: calendar_date) -> list[tuple[str, int]]:
        """Every active user's summed daily request count since window_start, one pass."""
        totals = self._window_totals(window_start)
        rows = await self._rows(select(totals))
        return [(str(row[totals.c.user_id]), int(row[totals.c.total])) for row in rows]

    async def latest_active_days(self) -> dict[str, str]:
        """Every user's latest UTC day with a request they started, as YYYY-MM-DD."""
        # pragma: no mutate start — the day is read back through the label object, not its name
        day = func.max(_utc_day()).label("day")
        # pragma: no mutate end
        rows = await self._rows(
            select(LLMCallRow.user_id, day)
            .where(
                LLMCallRow.charge_to_budget,
                LLMCallRow.user_id.is_not(None),
                _started_by_a_person(),
            )
            .group_by(LLMCallRow.user_id)
        )
        return {str(row[LLMCallRow.__table__.c.user_id]): str(row[day]) for row in rows}

    @staticmethod
    def _charged_daily(since_day: calendar_date, zone: Timezone) -> _DailyUsageSelect:
        """Per-user charged usage per day in zone from since_day: the base of every figure above."""
        request = func.coalesce(LLMCallRow.root_request_id, LLMCallRow.id)
        # pragma: no mutate start — func.date already returns a date through asyncpg; type_ only labels it
        day = func.date(
            func.timezone(literal(_zone_argument(zone)), LLMCallRow.created_at),
            type_=Date,
        ).label("day")
        # pragma: no mutate end
        return (
            select(
                LLMCallRow.user_id.label("user_id"),
                day,
                func.count(request.distinct()).filter(_started_by_a_person()).label("count"),
                func.sum(LLMCallRow.input_tokens).label("input_tokens"),
                func.sum(LLMCallRow.output_tokens).label("output_tokens"),
                func.sum(LLMCallRow.cached_tokens).label("cached_tokens"),
                func.sum(LLMCallRow.reasoning_tokens).label("reasoning_tokens"),
            )
            .where(
                LLMCallRow.charge_to_budget,
                LLMCallRow.user_id.is_not(None),
                LLMCallRow.created_at >= _local_midnight(since_day, zone),
            )
            .group_by(LLMCallRow.user_id, day)
        )

    def _window_totals(self, window_start: calendar_date) -> Subquery:
        daily = self._charged_daily(window_start, Timezone.utc()).subquery()
        return (
            select(daily.c.user_id, func.sum(daily.c.count).label("total"))
            .group_by(daily.c.user_id)
            .having(func.sum(daily.c.count) > 0)
            .subquery()
        )


llm_calls_repository = LLMCallsRepository()
