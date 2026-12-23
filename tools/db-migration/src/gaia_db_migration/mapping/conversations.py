"""The conversation runtime: heads, log entries, bot sessions (with owed reactions), the approval ledger."""

from collections.abc import Mapping, Sequence
import copy
from dataclasses import replace
from datetime import datetime
from typing import cast

from pydantic import BaseModel, ValidationError
from pymongo.database import Database
from sqlalchemy import select
from sqlalchemy.engine import RowMapping

from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_entries import (
    ENTRIES,
    ENTRY_COLUMNS,
    current_state,
    entry_values,
    logged_from_row,
)
from app.db.repositories.conversations import conversation_repository
from app.db.tables.conversations import ConversationRow
from app.models.bot_models import BotSessionDocument
from app.models.chat_models import SystemPurpose
from app.models.conversation_log_models import LoggedEntry
from app.models.conversation_models import ConversationDocument
from app.models.legacy_delivery import LEGACY_RUN_NOTIFY_KEY
from app.services.conversation.log_store_claim import alive_key
from gaia_db_migration.build import Rules, Shape, collection, mongo_id, plain
from gaia_db_migration.fidelity import UnfaithfulParseError, as_stored, canonical, parse
from gaia_db_migration.legacy_zones import legacy_zones
from gaia_db_migration.load import DocumentKey
from gaia_db_migration.mapping.keys import (
    CONVERSATION_OWNERS,
    CONVERSATIONS,
    TODOS,
    USERS,
    WORKFLOWS,
)
from gaia_db_migration.model_policy import zone_paths
from gaia_db_migration.normalise import (
    default_fields,
    document_time,
    drop_fields,
    iso_dates,
    null_empty,
    parse_iso,
)
from gaia_db_migration.source import RawDocument
from gaia_db_migration.spec import (
    CollectionSpec,
    Moved,
    Normaliser,
    OnMissing,
    Quarantined,
    Reference,
    Row,
    TableRows,
)
from gaia_db_migration.stored_models import (
    ENTRY_ADAPTER,
    ENTRY_VARIANTS,
    StoredConversationHead,
    StoredEntryEnvelope,
)

OWNED = Reference(("user_id",), USERS, OnMissing.DROP)
#: Written only by the retired log migration and its guard (decisions.yaml cleanup).
MIGRATION_MARKS = ("messages_archived", "migrated_fingerprint")
#: Unmodelled flags no code reads (design note, conversations).
DEAD_HEAD_FIELDS = ("has_live_approval", "is_onboarding_conversation")
HEAD_FIELDS = frozenset(StoredConversationHead.model_fields)
AWAITING = "awaiting_approval"
WORKFLOW_PATH = "metadata.workflow_id"
HOLO_CONVERSATION_PATH = "onboarding.holo_conversation_id"
#: metadata.workflow_title copies workflows.title; created_by is always the workflow system.
METADATA_COPIES = frozenset({"workflow_title", "created_by"})


def _unfaithful(error: UnfaithfulParseError) -> Quarantined:
    return Quarantined("; ".join(f"{f.path}: {f.reason}" for f in error.findings))


def conversation_created_at(document: RawDocument) -> RawDocument:
    """CreatedAt is an ISO string, else the ObjectId time (the column is NOT NULL); carry the instant the document model holds."""
    created = parse_iso(document.get("createdAt"), "createdAt") or document_time(document)
    return {**document, "createdAt": created}


def conversation_metadata(document: RawDocument) -> RawDocument:
    """Keep only metadata.workflow_id (the workflow_id column); its other keys copy other rows."""
    metadata = document.get("metadata")
    if not isinstance(metadata, Mapping):
        return document
    unknown = set(cast("Mapping[str, object]", metadata)) - METADATA_COPIES - {"workflow_id"}
    if unknown:
        raise Quarantined(f"metadata: unknown keys {sorted(unknown)}")
    return {**document, "metadata": {"workflow_id": metadata.get("workflow_id")}}


def holo_card_purpose(source: Database[RawDocument]) -> Normaliser:
    """Give each user's holo card conversation its purpose: it was seeded system-generated with none."""
    holo = {
        str(user["onboarding"]["holo_conversation_id"])
        for user in source["users"].find(
            {HOLO_CONVERSATION_PATH: {"$type": "string"}}, {HOLO_CONVERSATION_PATH: 1}
        )
    }

    def with_purpose(document: RawDocument) -> RawDocument:
        if document.get("system_purpose") is None and document["conversation_id"] in holo:
            return {**document, "system_purpose": SystemPurpose.HOLO_CARD.value}
        return document

    return with_purpose


def refuse_unflushed_outbox(document: RawDocument) -> RawDocument:
    """Refuse a head still holding staged entries: no row holds them yet, so flush them in Mongo first."""
    if document.get("outbox"):
        raise Quarantined("outbox: staged entries were never flushed into conversation_entries")
    return document


def _head(document: RawDocument) -> StoredConversationHead:
    try:
        return parse(StoredConversationHead, {k: document[k] for k in HEAD_FIELDS if k in document})
    except UnfaithfulParseError as error:
        raise _unfaithful(error) from None


def head_columns(document: RawDocument) -> Row:
    """Return the log's runtime columns and the workflow binding, which ConversationDocument does not hold."""
    head = _head(document)
    return {
        "created_at": document["createdAt"],
        "activity_at": document.get("updatedAt"),
        "log_head": head.log_head,
        "state": None if head.state is None else head.state.model_dump(mode="json"),
        "runner_epoch": head.runner_epoch,
        "runner_held_epoch": None if head.runner is None else head.runner.epoch,
        "workflow_id": (document.get("metadata") or {}).get("workflow_id"),
    }


def head_back(document: RawDocument, row: RowMapping) -> RawDocument:
    """Put the log's runtime columns and the workflow binding back into the head's Mongo shape."""
    stored = {k: v for k, v in document.items() if k != AWAITING}
    created = stored.get("createdAt")
    if isinstance(created, datetime):
        # The previous build reads createdAt as ISO text, so it goes back as text.
        stored["createdAt"] = created.isoformat()
    stored.update(log_head=row["log_head"], state=row["state"], runner_epoch=row["runner_epoch"])
    if row["runner_held_epoch"] is not None:
        stored["runner"] = {
            "epoch": row["runner_held_epoch"],
            "alive_key": alive_key(
                str(document["conversation_id"]), str(document["user_id"]), row["runner_held_epoch"]
            ),
        }
    if row["workflow_id"] is not None:
        stored["metadata"] = {"workflow_id": row["workflow_id"]}
    return stored


class ComparedHead(BaseModel):
    """What a head must read back as: its document and the log's runtime fields."""

    document: ConversationDocument
    log_head: int
    state: object
    holder: int | None
    runner_epoch: int


def _expect_head(document: RawDocument, doc: ConversationDocument) -> object:
    head = _head(document)
    log_head = head.log_head or 0
    return canonical(
        as_stored(
            ComparedHead(
                document=doc.model_copy(update={"awaiting_approval": False}),
                log_head=log_head,
                state=as_stored(current_state(head.state, log_head)),
                holder=None if head.runner is None else head.runner.epoch,
                runner_epoch=head.runner_epoch,
            )
        )
    )


async def _read_heads(keys: Sequence[str]) -> Mapping[str, object]:
    named = ConversationRow.conversation_id.in_(list(keys))
    heads = await conversation_repository._read_heads(named)
    # The repository's head no longer carries the runner columns, so they are read beside it.
    runners = {
        row["conversation_id"]: row
        for row in await conversation_repository._rows(
            select(
                ConversationRow.conversation_id,
                ConversationRow.runner_held_epoch,
                ConversationRow.runner_epoch,
            ).where(named)
        )
    }
    return {
        head.document.conversation_id: canonical(
            as_stored(
                ComparedHead(
                    document=head.document.model_copy(update={"awaiting_approval": False}),
                    log_head=head.log_head,
                    state=as_stored(head.state),
                    holder=runners[head.conversation_id]["runner_held_epoch"],
                    runner_epoch=runners[head.conversation_id]["runner_epoch"],
                )
            )
        )
        for head in heads
    }


def _parse_conversation(document: RawDocument) -> ConversationDocument:
    fields = {
        k: v for k, v in document.items() if k not in HEAD_FIELDS and k not in {"_id", "metadata"}
    }
    try:
        return parse(ConversationDocument, fields)
    except UnfaithfulParseError as error:
        raise _unfaithful(error) from None


def _expect_conversation(document: RawDocument) -> tuple[str, object]:
    doc = _parse_conversation(document)
    return doc.conversation_id, _expect_head(document, doc)


_CONVERSATIONS = collection(
    "conversations",
    conversation_repository,
    Rules(
        normalisers=(
            drop_fields(*MIGRATION_MARKS, *DEAD_HEAD_FIELDS),
            refuse_unflushed_outbox,
            conversation_created_at,
            conversation_metadata,
            default_fields(starred=False, is_unread=False, is_system_generated=False),
        ),
        references=(
            OWNED,
            Reference((WORKFLOW_PATH,), WORKFLOWS, OnMissing.NULL),
            Reference(("todo_id",), TODOS, OnMissing.NULL, deferred="todo_id"),
        ),
        dropped=HEAD_FIELDS | {"metadata", "metadata.*"},
        context=holo_card_purpose,
    ),
    Shape(extra_columns=head_columns, back=head_back),
)
CONVERSATION_SPEC = replace(_CONVERSATIONS, expect=_expect_conversation, read_back=_read_heads)


class StoredEntry(BaseModel):
    """A stored entry, split into where it sits in its log and the entry itself."""

    envelope: StoredEntryEnvelope
    logged: LoggedEntry


#: The legacy notify flag a run's trigger folds into its workflow_delivery on read.
ENTRY_FOLDED_FIELDS = frozenset({f"run.trigger.{LEGACY_RUN_NOTIFY_KEY}"})
#: Retired entry fields no reader needs, as dotted paths: the background browser job's flag,
#: and a todo run's report_form, kept on Mongo only so an older process could read entries.
RETIRED_ENTRY_FIELDS = frozenset({"result_follows", "run.report_form"})


def _without_retired(fields: RawDocument) -> RawDocument:
    """Return a copy of fields with every retired path removed, at whatever depth it sits."""
    kept = copy.deepcopy(fields)
    for path in RETIRED_ENTRY_FIELDS:
        *parents, leaf = path.split(".")
        holder: object = kept
        for key in parents:
            holder = holder.get(key) if isinstance(holder, dict) else None
        if isinstance(holder, dict):
            holder.pop(leaf, None)
    return kept


def _entry(document: RawDocument) -> StoredEntry:
    envelope_keys = set(StoredEntryEnvelope.model_fields)
    try:
        envelope = parse(
            StoredEntryEnvelope, {k: document[k] for k in envelope_keys if k in document}
        )
        outside = envelope_keys | {"_id"}
        entry_fields = _without_retired({k: v for k, v in document.items() if k not in outside})
        entry = ENTRY_ADAPTER.validate_python(entry_fields)
        parse(type(entry), entry_fields, dropped=ENTRY_FOLDED_FIELDS)
    except UnfaithfulParseError as error:
        raise _unfaithful(error) from None
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise Quarantined(
            f"entry.{where}: {first['type']}, not a log entry this build reads"
        ) from None
    if envelope.at is None:
        raise Quarantined("at: a log entry is stored without its time")
    logged = LoggedEntry(seq=envelope.seq, at=envelope.at, entry=entry)
    return StoredEntry(envelope=envelope, logged=logged)


def tool_data_empty_as_null(document: RawDocument) -> RawDocument:
    """Store an entry with no cards as NULL, which reads back as no cards."""
    if document.get("tool_data") == []:
        return {k: v for k, v in document.items() if k != "tool_data"}
    return document


def _move_entry(document: RawDocument) -> Moved:
    stored = _entry(document)
    envelope = stored.envelope
    row = {
        **entry_values(envelope.conversation_id, envelope.user_id, stored.logged),
        "id": str(document["_id"]),
        "outputs_dropped": envelope.outputs_dropped,
        "updated_at": envelope.at,
    }
    if row.get("revision") is None:
        row["revision"] = envelope.revision
    row.setdefault("tool_data", None)
    return Moved(key=str(document["_id"]), rows={"conversation_entries": [row]})


def _entry_compared(logged: LoggedEntry, outputs_dropped: bool) -> object:
    return canonical({"logged": as_stored(logged), "outputs_dropped": outputs_dropped})


def _expect_entry(document: RawDocument) -> tuple[str, object]:
    stored = _entry(document)
    envelope = stored.envelope
    return str(document["_id"]), _entry_compared(stored.logged, envelope.outputs_dropped)


async def _read_entries(keys: Sequence[str]) -> Mapping[str, object]:
    rows = await conversation_repository._rows(
        select(ENTRIES.id, ENTRIES.outputs_dropped, *ENTRY_COLUMNS).where(
            ENTRIES.id.in_(list(keys))
        )
    )
    return {
        str(row["id"]): _entry_compared(logged_from_row(row), row["outputs_dropped"])
        for row in rows
    }


async def _export_entries(keys: Sequence[DocumentKey]) -> Mapping[DocumentKey, RawDocument]:
    row_ids = [row_id for (row_id,) in keys]
    rows = await conversation_repository._rows(
        select(
            ENTRIES.id,
            ENTRIES.conversation_id,
            ENTRIES.user_id,
            ENTRIES.outputs_dropped,
            *ENTRY_COLUMNS,
        ).where(ENTRIES.id.in_(row_ids))
    )
    exported: dict[DocumentKey, RawDocument] = {}
    for row in rows:
        logged = logged_from_row(row)
        entry = plain(logged.entry.model_dump(by_alias=True))
        if not isinstance(entry, dict):
            raise TypeError("an entry did not dump to a document")
        document: RawDocument = {
            **cast("RawDocument", entry),
            "_id": mongo_id(str(row["id"])),
            "conversation_id": row["conversation_id"],
            "user_id": row["user_id"],
            "seq": logged.seq,
            "at": logged.at,
        }
        if "revision" not in entry and row["revision"] is not None:
            document["revision"] = row["revision"]
        if row["outputs_dropped"]:
            document["outputs_dropped"] = True
        exported[(str(row["id"]),)] = document
    return exported


ENTRY_SPEC = CollectionSpec(
    collection="conversation_entries",
    tables=("conversation_entries",),
    normalisers=(tool_data_empty_as_null, legacy_zones(zone_paths(*ENTRY_VARIANTS))),
    references=(
        OWNED,
        Reference(("conversation_id", "user_id"), CONVERSATION_OWNERS, OnMissing.DROP),
    ),
    move=_move_entry,
    expect=_expect_entry,
    read_back=_read_entries,
    key_columns=("id",),
    export=_export_entries,
)


def bot_session_rows(doc: BotSessionDocument) -> Row:
    """Return the delivery columns; all null when the session has delivered nothing yet."""
    delivery = doc.delivery
    partial = None if delivery is None else delivery.partial_reply
    return {
        "delivered_seq": None if delivery is None else delivery.delivered_seq,
        "owed_seq": None if delivery is None else delivery.owed_seq,
        "partial_reply_id": None if partial is None else partial.reply_id,
        "partial_reply_bubbles": None if partial is None else partial.bubbles,
        "partial_reply_open_message_ids": None
        if partial is None
        else list(partial.open_message_ids),
    }


def owed_reactions(doc: BotSessionDocument, row: Row) -> TableRows:
    owed = [] if doc.delivery is None else doc.delivery.owed_reactions
    return {
        "bot_session_owed_reactions": [
            {"session_id": str(row["id"]), **reaction.model_dump()} for reaction in owed
        ]
    }


CONVERSATION_SPECS: tuple[CollectionSpec, ...] = (
    CONVERSATION_SPEC,
    ENTRY_SPEC,
    collection(
        "bot_sessions",
        bot_session_repository,
        Rules(
            normalisers=(iso_dates("created_at", "updated_at"),),
            references=(Reference(("conversation_id",), CONVERSATIONS, OnMissing.DROP),),
        ),
        Shape(
            doc_columns=bot_session_rows,
            children=owed_reactions,
            child_tables=("bot_session_owed_reactions",),
        ),
    ),
    collection(
        "approval_ledger",
        approval_ledger_repository,
        Rules(
            normalisers=(
                drop_fields("blocked_by", "owner_resumed", "rationale"),
                null_empty("owner_run_type", "owner_id"),
            ),
            references=(OWNED, Reference(("conversation_id",), CONVERSATIONS, OnMissing.DROP)),
        ),
    ),
)
