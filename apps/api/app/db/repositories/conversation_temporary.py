"""Temporary chats' own writes and scans: marking one ended, and finding those that are over."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, inspect, or_, select, update as sql_update
from sqlalchemy.engine import RowMapping

from app.db.repositories.conversations import ConversationRepository, head_is
from app.db.tables.conversations import SWEEP_DUE, ConversationRow

_Head = ConversationRow
_HEAD_COLUMNS = inspect(_Head).columns
_WORKING = SWEEP_DUE.label("is_working")
_TEMPORARY = _Head.temporary.is_not(None)


@dataclass(frozen=True)
class OverChat:
    """A temporary chat that is over, and what still stands between it and its deletion."""

    conversation_id: str
    user_id: str
    #: A reply is owed or work is running.
    is_working: bool
    #: That work waits on the user, who has left.
    awaits_approval: bool


_OVER = (_Head.conversation_id, _Head.user_id, _WORKING, _Head.awaiting_approval)


def _over_chat(row: RowMapping) -> OverChat:
    return OverChat(
        conversation_id=str(row[_HEAD_COLUMNS.conversation_id]),
        user_id=str(row[_HEAD_COLUMNS.user_id]),
        is_working=bool(row[_WORKING]),
        awaits_approval=bool(row[_HEAD_COLUMNS.awaiting_approval]),
    )


class TemporaryChatRepository(ConversationRepository):
    """Ends temporary chats and finds the ones to delete."""

    async def end(self, conversation_id: str, *, user_id: str) -> OverChat | None:
        """Mark the user's temporary chat ended; None when it is not one. The first end's time is kept."""
        ended = await self._rows(
            sql_update(_Head)
            .where(*head_is(conversation_id, user_id), _TEMPORARY)
            .values(temporary_ended_at=func.coalesce(_Head.temporary_ended_at, func.now()))
            .returning(*_OVER)
        )
        return _over_chat(ended[0]) if ended else None

    async def has_ended(self, conversation_id: str, *, user_id: str) -> bool:
        """Whether the user's temporary chat was ended and only waits to be deleted."""
        return await self._exists(
            *head_is(conversation_id, user_id), _Head.temporary_ended_at.is_not(None)
        )

    async def ids_of(self, user_id: str) -> list[str]:
        """Every temporary chat of the user's not yet deleted."""
        return await self._distinct("conversation_id", _Head.user_id == user_id, _TEMPORARY)

    async def end_idle(self, idle_since: datetime) -> None:
        """End every temporary chat nobody wrote in after idle_since, unless GAIA is still working in it."""
        await self._rowcount(
            sql_update(_Head)
            .where(
                _TEMPORARY,
                _Head.temporary_ended_at.is_(None),
                _Head.activity_at < idle_since,
                or_(~SWEEP_DUE, _Head.awaiting_approval),
            )
            .values(temporary_ended_at=func.now())
        )

    async def list_over(self, limit: int) -> list[OverChat]:
        """Return up to limit ended temporary chats of every user, longest untouched first."""
        rows = await self._rows(
            select(*_OVER)
            .where(_TEMPORARY, _Head.temporary_ended_at.is_not(None))
            .order_by(_Head.activity_at)
            .limit(limit)
        )
        return [_over_chat(row) for row in rows]


temporary_chat_repository = TemporaryChatRepository()
