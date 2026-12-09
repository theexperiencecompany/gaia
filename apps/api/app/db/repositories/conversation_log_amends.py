"""The conversation log's amendments: a committed entry rewritten in place, under row locks.

Every amend locks the head before the entry (the order an append takes them in), so an amend and
an append never wait on each other in a cycle. A fenced amend holds the head FOR SHARE only while
its epoch holds the step: taking the step over is an UPDATE of the head, so it waits for the amend
to commit, and the fence and the write are one transaction.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, func, or_, select, update as sql_update

from app.db.repositories.conversation_entries import (
    ENTRIES,
    ENTRY_COLUMNS,
    content_values,
    logged_from_row,
)
from app.db.repositories.conversation_log_reads import LogReadRepository
from app.db.repositories.conversations import entries_of, head_is
from app.db.tables.conversations import ConversationEntryRow, ConversationRow
from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import PINNABLE_KINDS, LoggedEntry, Reply, UserMessage

_Head = ConversationRow


class LogAmendRepository(LogReadRepository):
    """Locked reads and in-place rewrites of one committed log entry."""

    async def hold_step(self, conversation_id: str, *, user_id: str, epoch: int) -> bool:
        """Lock the head FOR SHARE while epoch holds the step, for the rest of the unit; False when it does not."""
        held = await self._scalars(
            select(_Head.conversation_id)  # pragma: no mutate — only presence is read
            .where(*head_is(conversation_id, user_id), _Head.runner_held_epoch == epoch)
            .with_for_update(read=True)
        )
        return bool(held)

    async def entry_for_update(
        self, conversation_id: str, *, user_id: str, entry_id: str
    ) -> LoggedEntry | None:
        """Read the committed entry with this id and lock it for the rest of the unit; None when there is none."""
        return await self._locked_entry(conversation_id, user_id, ENTRIES.entry_id == entry_id)

    async def write_content(
        self, conversation_id: str, *, user_id: str, amended: LoggedEntry
    ) -> None:
        """Rewrite the content of the entry at amended's seq; its keys and commit time stay."""
        await self._rowcount(
            sql_update(ConversationEntryRow)
            .where(*entries_of(conversation_id, user_id), ENTRIES.seq == amended.seq)
            .values(content_values(amended))
        )

    async def set_pinned(
        self, conversation_id: str, *, user_id: str, message_id: str, pinned: bool
    ) -> bool:
        """Pin or unpin the user message with this id or the reply with this reply id; False when there is none.

        A pin changes what history shows, so it advances the activity time and announces the row.
        """
        async with unit_of_work() as uow:
            locked = await self._scalars(
                select(_Head.conversation_id)  # pragma: no mutate — only presence is read
                .where(*head_is(conversation_id, user_id))
                .with_for_update()
            )
            if not locked:
                return False
            target = await self._locked_entry(
                conversation_id,
                user_id,
                ENTRIES.kind.in_(sorted(PINNABLE_KINDS)),
                or_(ENTRIES.entry_id == message_id, ENTRIES.reply_id == message_id),
            )
            if target is None or not isinstance(entry := target.entry, UserMessage | Reply):
                return False
            if entry.pinned is pinned:
                return True
            revised = entry.model_copy(update={"pinned": pinned, "revision": entry.revision + 1})
            await self.write_content(
                conversation_id,
                user_id=user_id,
                amended=target.model_copy(update={"entry": revised}),
            )
            await self._rowcount(
                sql_update(_Head)
                .where(*head_is(conversation_id, user_id))
                .values(activity_at=func.now())
            )
            uow.after_commit(self._row_changed(conversation_id, user_id))
        return True

    async def _locked_entry(
        self, conversation_id: str, user_id: str, *where: ColumnElement[bool]
    ) -> LoggedEntry | None:
        rows = await self._rows(
            select(*ENTRY_COLUMNS)
            .where(*entries_of(conversation_id, user_id), *where)
            .order_by(ENTRIES.seq)
            .limit(1)
            .with_for_update()
        )
        return logged_from_row(rows[0]) if rows else None
