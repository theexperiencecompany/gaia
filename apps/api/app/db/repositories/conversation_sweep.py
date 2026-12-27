"""The heads with unsettled inputs or live work: the sweeper's, the bot followers', and a user's own running work."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import ColumnElement, inspect, select, tuple_

from app.db.repositories.conversation_entries import ENTRIES, current_state
from app.db.repositories.conversation_log_reads import LogReadRepository
from app.db.repositories.conversations import Head
from app.db.tables.conversations import SWEEP_DUE, ConversationRow
from app.models.conversation_log_models import ConversationState, LoggedEntry

_Head = ConversationRow
_HEAD_COLUMNS = inspect(_Head).columns


@dataclass(frozen=True)
class SweepHead:
    """A step-run head as the sweeper reads it; its conversation_id is where the next page starts."""

    conversation_id: str
    user_id: str
    state: ConversationState


@dataclass(frozen=True)
class RunningHead:
    """A conversation of the user's with something running, and the entry that caused the oldest of it."""

    head: Head
    cause: LoggedEntry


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

    async def list_running_of(self, user_id: str, *, besides: str) -> list[RunningHead]:
        """Return the user's conversations with live work or unanswered inputs, leaving out besides, oldest cause first."""
        # pragma: no mutate start — the causes read below is scoped to the user too, and an idle head has no cause to find
        due = (SWEEP_DUE, _Head.user_id == user_id, _Head.temporary.is_(None))
        # pragma: no mutate end
        heads = await self._read_heads(*due, _Head.conversation_id != besides)
        running = {(head.conversation_id, head.state.going_since): head for head in heads}
        if not running:
            return []
        causes = await self._find_entries(
            user_id, tuple_(ENTRIES.conversation_id, ENTRIES.seq).in_(list(running))
        )
        return [
            RunningHead(running[row.conversation_id, row.logged.seq], row.logged) for row in causes
        ]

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
