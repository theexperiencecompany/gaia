"""Temporary chats' own writes and scans: marking one ended, and finding those that are over."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, func, inspect, or_, select, update as sql_update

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


class TemporaryChatRepository(ConversationRepository):
    """Ends temporary chats and finds the ones to delete."""

    async def end(self, conversation_id: str, *, user_id: str) -> bool:
        """Mark the user's temporary chat ended; False when it is not one. The first end's time is kept."""
        ended = await self._scalars(
            sql_update(_Head)
            .where(*head_is(conversation_id, user_id), _TEMPORARY)
            .values(temporary_ended_at=func.coalesce(_Head.temporary_ended_at, func.now()))
            .returning(_Head.conversation_id)
        )
        return bool(ended)

    async def has_ended(self, conversation_id: str, *, user_id: str) -> bool:
        """Whether the user's temporary chat was ended and only waits to be deleted."""
        return await self._exists(
            *head_is(conversation_id, user_id), _Head.temporary_ended_at.is_not(None)
        )

    async def over(self, conversation_id: str, *, user_id: str) -> OverChat | None:
        """Return the user's ended temporary chat; None once it is gone, or was never ended."""
        found = await self._over(
            *head_is(conversation_id, user_id), _Head.temporary_ended_at.is_not(None), limit=1
        )
        return found[0] if found else None

    async def ids_of(self, user_id: str) -> list[str]:
        """Every temporary chat of the user's not yet deleted."""
        return await self._distinct("conversation_id", _Head.user_id == user_id, _TEMPORARY)

    async def end_idle(self, idle_since: datetime) -> int:
        """End every temporary chat nobody wrote in after idle_since that has nothing left to finish."""
        ended = await self._scalars(
            sql_update(_Head)
            .where(
                _TEMPORARY,
                _Head.temporary_ended_at.is_(None),
                _Head.activity_at < idle_since,
                or_(~SWEEP_DUE, _Head.awaiting_approval),
            )
            .values(temporary_ended_at=func.now())
            .returning(_Head.conversation_id)
        )
        return len(ended)

    async def list_over(self, limit: int) -> list[OverChat]:
        """Return up to limit ended temporary chats of every user, longest untouched first."""
        return await self._over(_TEMPORARY, _Head.temporary_ended_at.is_not(None), limit=limit)

    async def _over(self, *where: ColumnElement[bool], limit: int) -> list[OverChat]:
        rows = await self._rows(
            select(
                _Head.conversation_id,
                _Head.user_id,
                _WORKING,
                _Head.awaiting_approval,
            )
            .where(*where)
            .order_by(_Head.activity_at)
            .limit(limit)
        )
        return [
            OverChat(
                conversation_id=str(row[_HEAD_COLUMNS.conversation_id]),
                user_id=str(row[_HEAD_COLUMNS.user_id]),
                is_working=bool(row[_WORKING]),
                awaits_approval=bool(row[_HEAD_COLUMNS.awaiting_approval]),
            )
            for row in rows
        ]


temporary_chat_repository = TemporaryChatRepository()
