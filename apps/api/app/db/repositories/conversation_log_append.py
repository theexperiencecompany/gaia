"""The conversation log's append: read the head an entry is reduced against, then commit it conditionally.

The head stores the log's fold (state), its step holder (runner_held_epoch) and the last epoch
handed out (runner_epoch). A commit is one transaction: an UPDATE of the head guarded on the
log_head and comms phase it was read at (and the holder, when fenced), then the entry's INSERT.
The guarded UPDATE takes the head's row lock, so concurrent appends serialize on seq: a loser's
UPDATE waits for the winner's commit, re-reads the moved head, matches nothing, and retries.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy import ColumnElement, func, insert, inspect, select, update as sql_update

from app.constants.chat import ConversationSource
from app.db.repositories.conversation_entries import ENTRIES, current_state, entry_values
from app.db.repositories.conversations import ConversationRepository, entries_of, head_is
from app.db.tables.conversations import ConversationEntryRow, ConversationRow
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.conversation_log_models import (
    SYNCED_KINDS,
    CommsPhase,
    ConversationState,
    LoggedEntry,
)

_Head = ConversationRow
_HEAD_COLUMNS = inspect(_Head).columns
_KNOWN_SEQ = "known_seq"


@dataclass(frozen=True)
class LogHead:
    """A conversation head as the log reads it before a write."""

    conversation_id: str
    user_id: str
    source: ConversationSource
    log_head: int
    state: ConversationState
    # The comms phase the head stored; None while it stores no state yet.
    stored_comms: CommsPhase | None
    holder: int | None
    runner_epoch: int
    # The seq of the entry the append asked about, when it is already committed.
    known: Mapping[str, int]


class LogAppendRepository(ConversationRepository):
    """The read-then-conditionally-commit pair an append runs on the conversations head."""

    async def read_log_head(
        self, conversation_id: str, *, user_id: str, entry_id: str | None = None
    ) -> LogHead | None:
        """Read the head, and entry_id's seq when it is already committed; None for a missing conversation."""
        # One trip for both: an append reads this first, several times a turn.
        known_seq = (
            select(ENTRIES.seq)
            .where(*entries_of(conversation_id, user_id), ENTRIES.entry_id == entry_id)
            .scalar_subquery()
            .label(_KNOWN_SEQ)
        )
        rows = await self._rows(
            select(
                _Head.log_head,
                _Head.state,
                _Head.runner_held_epoch,
                _Head.runner_epoch,
                _Head.source,
                *([] if entry_id is None else [known_seq]),
            ).where(*head_is(conversation_id, user_id))
        )
        if not rows:
            return None
        row = rows[0]
        seq = None if entry_id is None else row[_KNOWN_SEQ]
        known = {} if entry_id is None or seq is None else {entry_id: int(str(seq))}
        log_head = int(row[_HEAD_COLUMNS.log_head] or 0)
        stored_state = row[_HEAD_COLUMNS.state]
        stored = None if stored_state is None else ConversationState.model_validate(stored_state)
        return LogHead(
            conversation_id=conversation_id,
            user_id=user_id,
            source=ConversationSource(str(row[_HEAD_COLUMNS.source])),
            log_head=log_head,
            state=current_state(stored, log_head),
            stored_comms=None if stored is None else stored.comms,
            holder=row[_HEAD_COLUMNS.runner_held_epoch],
            runner_epoch=int(row[_HEAD_COLUMNS.runner_epoch]),
            known=known,
        )

    @unit_of_work
    async def commit_log_entry(
        self,
        head: LogHead,
        logged: LoggedEntry,
        state: ConversationState,
        *,
        epoch: int | None,
        unread: bool = False,
    ) -> bool:
        """Commit logged and the state after it, only while the head is as read (and held by epoch when given).

        unread also marks the conversation unread. An entry that changes what history shows (a
        message, its settle) advances the activity time, so batch sync and the activity signal see it.
        """
        guard: list[ColumnElement[bool]] = [
            *head_is(head.conversation_id, head.user_id),
            func.coalesce(_Head.log_head, 0) == head.log_head,
            _comms_as_read(head.stored_comms),
        ]
        if epoch is not None:
            guard.append(_Head.runner_held_epoch == epoch)
        advances_sync = unread or logged.entry.kind in SYNCED_KINDS
        # pragma: no mutate start — the state holds only json-native values and str enums
        state_document = state.model_dump(mode="json")
        # pragma: no mutate end
        values: dict[str, object] = {"log_head": logged.seq, "state": state_document}
        if unread:
            values["is_unread"] = True
        if advances_sync:
            values["activity_at"] = func.now()
        uow = current_unit()
        moved = await self._rowcount(sql_update(_Head).where(*guard).values(values))
        if not moved:
            return False
        await self._rowcount(
            insert(ConversationEntryRow).values(
                entry_values(head.conversation_id, head.user_id, logged)
            )
        )
        if advances_sync:
            uow.after_commit(self._row_changed(head.conversation_id, head.user_id))
        return True


def _comms_as_read(comms: CommsPhase | None) -> ColumnElement[bool]:
    # set_comms writes state.comms outside an append: an append computed against an older phase must not undo it.
    if comms is None:
        return _Head.state.is_(None)
    return _Head.comms == comms.value
