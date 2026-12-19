"""The conversation log's reads: its entries in seq order, and what the head has not settled yet.

Every read is bounded by the log_head its head read saw, so an entry an append commits meanwhile
is never returned beside a state that does not account for it.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.db.repositories.conversation_entries import EntryWindow
from app.db.repositories.conversations import (
    ConversationRepository,
    Head,
    StoredRow,
    head_is,
    read_beside,
)
from app.models.conversation_log_models import (
    ConversationState,
    EntryKind,
    LoggedEntry,
    ScreenWindow,
    UserMessage,
)

_USER_MESSAGES: frozenset[str] = frozenset({EntryKind.USER_MESSAGE})


class LogReadRepository(ConversationRepository):
    """Reads of the conversation log's entries, each bounded by one read of the head."""

    async def read_log(
        self,
        conversation_id: str,
        *,
        user_id: str,
        after_seq: int = 0,
        through_seq: int | None = None,
        ids: Sequence[str] | None = None,
        reply_ids: Sequence[str] | None = None,
    ) -> list[LoggedEntry] | None:
        """Return the log entries after after_seq (through through_seq, of ids) in seq order; None for a missing conversation."""
        before = None if through_seq is None else through_seq + 1
        window = EntryWindow(after_seq=after_seq, before_seq=before, ids=ids, reply_ids=reply_ids)
        return await self._read_window(conversation_id, user_id, window)

    async def read_task_entries(
        self, conversation_id: str, *, user_id: str, through_seq: int, task_ids: Sequence[str]
    ) -> list[LoggedEntry] | None:
        """Return the entries of these tasks through through_seq, however far back they sit; None for a missing conversation."""
        window = EntryWindow(before_seq=through_seq + 1, named={"task_id": task_ids})
        return await self._read_window(conversation_id, user_id, window)

    async def read_screen(
        self, conversation_id: str, *, user_id: str, after: int | None, limit: int
    ) -> ScreenWindow | None:
        """Return the entries after after (the newest limit when None) a screen projects from; None for a missing conversation."""
        head = await self._one_head(conversation_id, user_id)
        if head is None:
            return None
        # The newest entry always: a run that holds none has nowhere to reach back from.
        tail = (
            EntryWindow(limit=limit)
            if after is None
            else EntryWindow(after_seq=min(after, head.log_head - 1))
        )
        run = await self._from_newest_message(head, await self._entries(head, tail), limit)
        # Running work and the reply being written change on screen until they end.
        running = [work.task_id for work in head.state.work]
        run = await self._with_openers(head, run, running, head.state.open_reply)

        # A reply the run holds settles in the run, so only the entries it names are ever missing.
        async def lookup(ids: Sequence[str], _replies: Sequence[str]) -> list[StoredRow]:
            named = await self._entries(head, EntryWindow(ids=ids))
            # pragma: no mutate start — read_beside reads each row's entry, never its conversation
            return [StoredRow(conversation_id, logged) for logged in named]
            # pragma: no mutate end

        # pragma: no mutate start — read_beside reads each row's entry, never its conversation
        rows = [StoredRow(conversation_id, logged) for logged in run]
        # pragma: no mutate end
        beside = await read_beside(rows, lookup)
        entries = sorted([*run, *(row.logged for row in beside)], key=lambda logged: logged.seq)
        return ScreenWindow(entries=entries, start=run[0].seq if run else 1)

    async def _from_newest_message(
        self, head: Head, run: list[LoggedEntry], limit: int
    ) -> list[LoggedEntry]:
        """Extend run back to the newest user message among the newest limit seqs, which a chat platform shows typing on."""
        if not run or any(isinstance(logged.entry, UserMessage) for logged in run):
            return run
        # The run holds no user message, so the newest of the log's last limit seqs is before it.
        newest = EntryWindow(after_seq=max(head.log_head - limit, 0), limit=1, kinds=_USER_MESSAGES)
        found = await self._entries(head, newest)
        if not found:
            return run
        span = EntryWindow(after_seq=found[0].seq - 1, before_seq=run[0].seq)
        return [*await self._entries(head, span), *run]

    async def read_pinned(self, conversation_id: str, *, user_id: str) -> list[LoggedEntry] | None:
        """Return the entries the user pinned, in seq order; None for a missing conversation."""
        return await self._read_window(conversation_id, user_id, EntryWindow(pinned=True))

    async def read_unsettled(
        self, conversation_id: str, *, user_id: str
    ) -> tuple[ConversationState, list[LoggedEntry]] | None:
        """Return the state at the head and the entries after what it settled or stopped, through that head; None for a missing conversation."""
        head = await self._one_head(conversation_id, user_id)
        if head is None:
            return None
        since = max(head.state.settled_through, head.state.stopped_through)
        return head.state, await self._entries(head, EntryWindow(after_seq=since))

    async def _read_window(
        self, conversation_id: str, user_id: str, window: EntryWindow
    ) -> list[LoggedEntry] | None:
        head = await self._one_head(conversation_id, user_id)
        return None if head is None else await self._entries(head, window)

    async def _one_head(self, conversation_id: str, user_id: str) -> Head | None:
        heads = await self._read_heads(*head_is(conversation_id, user_id))
        return heads[0] if heads else None
