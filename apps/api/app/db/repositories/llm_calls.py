"""Repository for the llm_calls table: one row per priced model call.

The permanent ledger of every priced LLM call, written from the one seam both metering routes
share (app.services.llm_metering._record). Answers what usage_daily's per-day rollup cannot:
which call, on what model, in which conversation, under which agent. No prompt or completion
text is stored. Rows expire after 90 days (app/db/retention.py); the durable per-day history
stays in usage_daily.
"""

from collections.abc import Sequence
from datetime import datetime
import re
from typing import NamedTuple

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.general import EXECUTOR_THREAD_PREFIX, SPAWN_THREAD_PREFIX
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

    async def token_totals_for_user(self, user_id: str) -> tuple[int, int]:
        """Return the input and output tokens every call made for one user adds up to."""
        [totals] = await self._rows(
            select(
                func.coalesce(func.sum(LLMCallRow.input_tokens), 0).label("input"),
                func.coalesce(func.sum(LLMCallRow.output_tokens), 0).label("output"),
            ).where(LLMCallRow.user_id == user_id)
        )
        return int(totals["input"]), int(totals["output"])

    async def cost_since(self, user_id: str, since: datetime) -> float:
        """Return what one user's calls since since cost, charged and background alike."""
        [total] = await self._scalars(
            select(func.coalesce(func.sum(LLMCallRow.cost_usd), 0.0)).where(
                LLMCallRow.user_id == user_id, LLMCallRow.created_at >= since
            )
        )
        return float(str(total))


llm_calls_repository = LLMCallsRepository()
