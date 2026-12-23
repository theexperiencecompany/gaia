"""How a conversation's log entries are stored: one conversation_entries row each, and the windows reads ask for.

A row keeps the fields every read keys on as columns (kind, text, reply_id, task_id, approval_id,
pinned, tool_data, revision) and the rest of the entry, shaped by its kind, in body. Only the
log's append inserts a row, in the transaction that moves the head's log_head to its seq.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, get_args

from pydantic import BaseModel, ValidationError
from sqlalchemy import ColumnElement, false, null, or_
from sqlalchemy.engine import RowMapping

from app.db.tables.conversations import ConversationEntryRow
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    BargeIn,
    CommsPhase,
    ConversationState,
    Entry,
    EntryKind,
    LoggedEntry,
    Notice,
    Reply,
    ReplySettled,
    StopRequested,
    TodoWoke,
    UserMessage,
    WaitMet,
    WorkFinished,
    WorkflowFired,
    WorkStarted,
)
from app.utils.errors import ConversationStoreError
from app.utils.narrowing import is_json_object
from shared.py.ids import new_object_id

#: The fold of a log with no entries yet: what a head that stores no state holds.
EMPTY_LOG_STATE = ConversationState(
    head=0,
    settled_through=0,
    stopped_through=0,
    unsettled_waking=(),
    comms=CommsPhase.IDLE,
    open_reply=None,
    work=(),
)
#: The kinds that open what a later entry completes: a reply its settle, a task its finish, an approval its decision.
OPENER_KINDS: frozenset[str] = frozenset(
    {EntryKind.REPLY, EntryKind.WORK_STARTED, EntryKind.APPROVAL_REQUESTED}
)

ENTRIES = ConversationEntryRow.__table__.c
_KIND = "kind"
_TEXT = "text"
#: Each entry kind's model, so a row reads back only the column fields its kind declares.
_MODELS: Final[dict[str, type[BaseModel]]] = {
    str(model.model_fields[_KIND].default): model for model in get_args(get_args(Entry)[0])
}
#: Entry fields stored as their own columns; every other field is stored in body.
_COLUMN_FIELDS: Final = (_TEXT, "reply_id", "task_id", "approval_id", "pinned", "revision")
_TOOL_DATA = "tool_data"
#: The columns a read selects, by name, for logged_from_row.
ENTRY_COLUMNS: Final = tuple(
    ENTRIES[name] for name in ("seq", "at", "entry_id", "kind", *_COLUMN_FIELDS, _TOOL_DATA, "body")
)
#: The columns a window names entries by: an opener's reply, task or approval.
_NAMED_COLUMNS: Final = {name: ENTRIES[name] for name in ("reply_id", "task_id", "approval_id")}


def current_state(state: ConversationState | None, log_head: int) -> ConversationState:
    """Return the stored fold at log_head, the empty fold for a head with none yet."""
    return (state or EMPTY_LOG_STATE).model_copy(update={"head": log_head})


def entry_values(conversation_id: str, user_id: str, logged: LoggedEntry) -> dict[str, object]:
    """Return the conversation_entries row an appended entry is inserted as."""
    return {
        "id": new_object_id(),
        "conversation_id": conversation_id,
        "user_id": user_id,
        "seq": logged.seq,
        "at": logged.at,
        "entry_id": logged.entry.id,
        **content_values(logged),
    }


def content_values(logged: LoggedEntry) -> dict[str, object]:
    """Return the columns an entry's content is stored in: its keyed fields, its cards, and the rest as body."""
    fields = logged.entry.model_dump(mode="json")
    del fields["id"]
    values: dict[str, object] = {"kind": fields.pop("kind")}
    for name in _COLUMN_FIELDS:
        if name in fields:
            values[name] = fields.pop(name)
    if values.get(_TEXT) == "":
        values[_TEXT] = null()
    if _TOOL_DATA in fields:
        # An entry with no cards stores NULL, as the transfer writes an empty list.
        values[_TOOL_DATA] = fields.pop(_TOOL_DATA) or null()
    values["body"] = fields
    return values


class _StoredEntry(BaseModel):
    """The ENTRY_COLUMNS of one conversation_entries row, as a read returns them."""

    seq: int
    at: datetime
    entry_id: str
    kind: str
    text: object = None
    reply_id: object = None
    task_id: object = None
    approval_id: object = None
    pinned: object = None
    revision: object = None
    tool_data: object = None
    body: object = None


def logged_from_row(row: RowMapping | Mapping[str, object]) -> LoggedEntry:
    """Read a conversation_entries row (selected with ENTRY_COLUMNS) back as the log entry it holds."""
    stored = _StoredEntry.model_validate(dict(row))
    model = _MODELS.get(stored.kind)
    unreadable = ConversationStoreError(
        message="a stored conversation entry is not a log entry this build reads",
        meta={"seq": str(stored.seq), "kind": stored.kind},
    )
    if model is None or not is_json_object(stored.body):
        raise unreadable
    fields: dict[str, object] = {**stored.body, "id": stored.entry_id, "kind": stored.kind}
    for name in (*_COLUMN_FIELDS, _TOOL_DATA):
        if name in model.model_fields and getattr(stored, name) is not None:
            fields[name] = getattr(stored, name)
    if _TEXT in model.model_fields and stored.text is None:
        # content_values stores an empty text as NULL (the column refuses "").
        fields[_TEXT] = ""
    try:
        return LoggedEntry.model_validate({"seq": stored.seq, "at": stored.at, "entry": fields})
    except ValidationError as error:
        raise unreadable from error


def openers_outside(
    page: Sequence[LoggedEntry], running: Iterable[str] = (), replying: str | None = None
) -> dict[str, list[str]]:
    """Return, by the field that names them, the openers page's entries complete, or of running tasks and the open reply, that page lacks."""
    replies: set[str] = set() if replying is None else {replying}
    tasks: set[str] = set(running)
    approvals: set[str] = set()
    held_replies: set[str] = set()
    held_tasks: set[str] = set()
    held_approvals: set[str] = set()
    for logged in page:
        match logged.entry:
            case Reply(reply_id=reply_id):
                held_replies.add(reply_id)
            case WorkStarted(task_id=task_id, joins=joined):
                held_tasks.add(task_id)
                if joined is not None:
                    tasks.add(joined)
            case ApprovalRequested(task_id=task_id, approval_id=approval_id):
                held_approvals.add(approval_id)
                tasks.add(task_id)
            case ReplySettled(reply_id=reply_id):
                replies.add(reply_id)
            case WorkFinished(task_id=task_id):
                tasks.add(task_id)
            case ApprovalDecided(approval_id=approval_id):
                approvals.add(approval_id)
            case (
                UserMessage()
                | StopRequested()
                | BargeIn()
                | WorkflowFired()
                | TodoWoke()
                | Notice()
                | WaitMet()
            ):
                pass
    wanted = {
        "reply_id": (replies, held_replies),
        "task_id": (tasks, held_tasks),
        "approval_id": (approvals, held_approvals),
    }
    return {field: sorted(names - held) for field, (names, held) in wanted.items() if names - held}


@dataclass(frozen=True)
class EntryWindow:
    """Which log entries of a conversation a read asks for: a seq range, the newest limit, these ids or replies.

    kinds narrows the read (every kind by default); ids, reply_ids and named together match an
    entry with one of the ids, one of the reply ids, or one of a named column's values.
    """

    after_seq: int = 0
    before_seq: int | None = None
    limit: int | None = None
    newest_first: bool = False
    ids: Sequence[str] | None = None
    reply_ids: Sequence[str] | None = None
    # An entry whose column holds one of the names, as openers_outside names them.
    named: Mapping[str, Sequence[str]] | None = None
    kinds: frozenset[str] | None = None
    # Only the entries the user pinned.
    pinned: bool = False

    def clauses(self, log_head: int) -> list[ColumnElement[bool]]:
        """Return the conditions an entry of a conversation at log_head meets to be in the window."""
        upper = log_head if self.before_seq is None else min(log_head, self.before_seq - 1)
        clauses: list[ColumnElement[bool]] = [
            ENTRIES.seq > self.after_seq,
            ENTRIES.seq <= upper,
        ]
        if self.kinds is not None:
            clauses.append(ENTRIES.kind.in_(sorted(self.kinds)))
        if self.pinned:
            clauses.append(ENTRIES.pinned)
        if self.ids is not None or self.reply_ids is not None or self.named is not None:
            clauses.append(or_(false(), *self._named_clauses()))
        return clauses

    def _named_clauses(self) -> list[ColumnElement[bool]]:
        named: list[ColumnElement[bool]] = []
        if self.ids is not None:
            named.append(ENTRIES.entry_id.in_(list(self.ids)))
        if self.reply_ids is not None:
            named.append(ENTRIES.reply_id.in_(list(self.reply_ids)))
        for field, names in (self.named or {}).items():
            named.append(_NAMED_COLUMNS[field].in_(list(names)))
        return named
