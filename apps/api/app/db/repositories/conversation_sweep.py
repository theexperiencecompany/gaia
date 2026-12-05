"""The heads the sweeper and the bot followers visit: unsettled inputs or live work."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import ColumnElement, select, text
from sqlalchemy.sql.expression import Grouping

from app.db.repositories.conversation_entries import current_state
from app.db.repositories.conversation_log_reads import LogReadRepository
from app.db.tables.conversations import SWEEP_DUE, ConversationRow
from app.models.conversation_log_models import ConversationState

_Head = ConversationRow


@dataclass(frozen=True)
class SweepHead:
    """A step-run head as the sweeper reads it; cursor is its id, where the next page starts."""

    cursor: str
    conversation_id: str
    user_id: str
    state: ConversationState


class ConversationSweepRepository(LogReadRepository):
    """The due-head scans over the sweep index, beside the log reads a sweep finishes with."""

    async def list_heads_to_sweep(self, limit: int, after: str | None) -> list[SweepHead]:
        """Return up to limit heads with unsettled inputs or live work, in id order past after."""
        return await self._due_heads(limit, *(() if after is None else (_Head.id > after,)))

    async def list_live_heads(self, source: str, limit: int) -> list[SweepHead]:
        """Return the source's heads with live work or unanswered inputs (an open reply has its inputs unsettled)."""
        return await self._due_heads(limit, _Head.source == source)

    async def _due_heads(self, limit: int, *where: ColumnElement[bool]) -> list[SweepHead]:
        """Read up to limit due heads matching where along the sweep index, in id order."""
        rows = await self._rows(
            select(_Head.id, _Head.conversation_id, _Head.user_id, _Head.log_head, _Head.state)
            # Parenthesized: SWEEP_DUE is an OR, and bare it would swallow every other condition.
            .where(Grouping(text(SWEEP_DUE)), *where)
            .order_by(_Head.id)
            .limit(limit)
        )
        return [
            SweepHead(
                cursor=str(row["id"]),
                conversation_id=str(row["conversation_id"]),
                user_id=str(row["user_id"]),
                state=current_state(
                    ConversationState.model_validate(row["state"]), int(row["log_head"] or 0)
                ),
            )
            for row in rows
        ]


conversation_sweep_repository = ConversationSweepRepository()
