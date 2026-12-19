"""The heads the sweeper and the bot followers visit: unsettled inputs or live work."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import ColumnElement, inspect, select

from app.db.repositories.conversation_entries import current_state
from app.db.repositories.conversation_log_reads import LogReadRepository
from app.db.tables.conversations import SWEEP_DUE, ConversationRow
from app.models.conversation_log_models import ConversationState

_Head = ConversationRow
_HEAD_COLUMNS = inspect(_Head).columns


@dataclass(frozen=True)
class SweepHead:
    """A step-run head as the sweeper reads it; its conversation_id is where the next page starts."""

    conversation_id: str
    user_id: str
    state: ConversationState


class ConversationSweepRepository(LogReadRepository):
    """The due-head scans over the sweep index, beside the log reads a sweep finishes with."""

    async def list_heads_to_sweep(self, limit: int, after: str | None) -> list[SweepHead]:
        """Return up to limit heads with unsettled inputs or live work, in key order past after."""
        return await self._due_heads(
            limit, *(() if after is None else (_Head.conversation_id > after,))
        )

    async def list_live_heads(self, source: str, limit: int) -> list[SweepHead]:
        """Return the source's heads with live work or unanswered inputs (an open reply has its inputs unsettled)."""
        return await self._due_heads(limit, _Head.source == source)

    async def _due_heads(self, limit: int, *where: ColumnElement[bool]) -> list[SweepHead]:
        """Read up to limit due heads matching where along the sweep index, in key order."""
        rows = await self._rows(
            select(_Head.conversation_id, _Head.user_id, _Head.log_head, _Head.state)
            .where(SWEEP_DUE, *where)
            .order_by(_Head.conversation_id)
            .limit(limit)
        )
        return [
            SweepHead(
                conversation_id=str(row[_HEAD_COLUMNS.conversation_id]),
                user_id=str(row[_HEAD_COLUMNS.user_id]),
                state=current_state(
                    ConversationState.model_validate(row[_HEAD_COLUMNS.state]),
                    int(row[_HEAD_COLUMNS.log_head] or 0),
                ),
            )
            for row in rows
        ]


conversation_sweep_repository = ConversationSweepRepository()
