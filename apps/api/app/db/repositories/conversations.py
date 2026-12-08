"""Repository for a conversation's head (the conversations collection) and its entry log (conversation_entries).

Identity is the business key conversation_id scoped to user_id, never Mongo's
ObjectId _id. The log's entries are one document each, ordered by a seq that
only one conditional head write allocates. A committed entry sits in the
head's outbox until a flush copies it into conversation_entries; every read
unions the two through _union_for, head first. A conversation reads as pages of
its entries (_page); only search and pins project entries into messages.

Uncached. createdAt (ISO string) and updatedAt (BSON date) are a legacy camelCase pair;
each mutating method that must advance the sync clock bumps updatedAt explicitly.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime

from pymongo import ReplaceOne, UpdateOne
from pymongo.errors import BulkWriteError, DuplicateKeyError

from app.constants.chat import (
    CONVERSATION_ENTRIES_COLLECTION,
    CONVERSATION_READ_LIMIT,
)
from app.constants.conversation import CONVERSATION_LIST_CHANGED_EVENT
from app.core.websocket_manager import websocket_manager
from app.db.repositories.base import UserScopedRepository
from app.db.repositories.conversation_entries import (
    AWAITING_APPROVAL,
    AWAITING_APPROVAL_STAGE,
    DROP_EMBEDDED_STAGE,
    LOG_HEAD_FIELD,
    OPENER_KINDS,
    OUTBOX_FIELD,
    REVISION_FIELD,
    STATE_FIELD,
    EntryWindow,
    Head,
    StoredRow,
    at_its_seq,
    committed_at,
    current_state,
    head_fields,
    head_from_raw,
    head_with_existing,
    is_same_entry,
    logged_of,
    newest,
    openers_outside,
    outbox_entries_matching,
    store_errors,
    stored_entries_matching,
    stored_row,
)
from app.models.artifact_models import ArtifactRegistryEntry
from app.models.chat_models import (
    BOT_CONVERSATION_SOURCES,
    ConversationSource,
    ConversationSyncItem,
    SystemPurpose,
)
from app.models.conversation_frame_models import EntryFrame, state_frame
from app.models.conversation_log_models import (
    PINNABLE_KINDS,
    TEXT_KINDS,
    EntryKind,
    LoggedEntry,
    Notice,
    Reply,
    UserMessage,
)
from app.models.conversation_models import (
    BotReplyRow,
    BulkWriteDetails,
    ConversationDescriptionHit,
    ConversationDocument,
    ConversationHead,
    ConversationMessageHit,
    ConversationSearchResults,
    ConversationSummary,
    ConversationUpdate,
    EntryAddress,
    LogPage,
    StoredConversation,
    StoredEntry,
    _ConnectedAppGrantRow,
    _ConversationIdRow,
    _ConversationOwnerRow,
    _SourceRow,
    _SystemGeneratedRow,
    _TodoBindingRow,
)
from app.services.conversation.screen import RELATED_KINDS, needed_beside, text_item
from app.utils.artifact_utils import FILE_LINKS
from app.utils.errors import (
    ConversationAlreadyExistsError,
    ConversationIdTakenError,
    ConversationStoreError,
)
from app.utils.hot_path import after_reply_shown
from shared.py.wide_events import spawn_logged_task

#: A quote, a settle's quote, an approval, its work: the longest chain a message reads beside it.
_BESIDE_PASSES = 4
_BOT_SOURCE_VALUES: list[str] = [s.value for s in BOT_CONVERSATION_SOURCES]
#: The entries that carry follow-up actions: GAIA's replies and notices.
_FOLLOW_UP_KINDS: frozenset[str] = frozenset({EntryKind.REPLY, EntryKind.NOTICE})
_NEWEST_FIRST: list[tuple[str, int]] = [("seq", -1)]
_OUTBOX_FIELDS: dict[str, object] = {"conversation_id": 1, "user_id": 1, OUTBOX_FIELD: 1}
_ENTRY_KEY_FIELDS: dict[str, object] = {"_id": 0, "id": 1, "seq": 1}
_DUPLICATE_KEY_CODE = 11000
_SUMMARY_PROJECTION: dict[str, object] = {
    "_id": 0,
    "conversation_id": 1,
    "user_id": 1,
    "description": 1,
    "starred": 1,
    "is_system_generated": 1,
    "system_purpose": 1,
    "is_unread": 1,
    "source": 1,
    "awaiting_approval": AWAITING_APPROVAL,
    "createdAt": 1,
    "updatedAt": 1,
}


class ConversationRepository(UserScopedRepository[ConversationDocument, ConversationUpdate]):
    """The conversations collection repository (the chat hot path).

    Identity is the business key conversation_id; caching is disabled
    (see the module docstring for why)."""

    collection_name = "conversations"
    document_model = ConversationDocument
    update_model = ConversationUpdate
    uses_object_id = True
    identity_field = "conversation_id"

    # ---- conversation-list reads (projected: no messages) ----

    async def list_starred_summaries(self, user_id: str) -> list[ConversationSummary]:
        """Return the user's starred conversations (projected summaries, newest first)."""
        return await self._aggregate(
            [
                {"$match": {"user_id": user_id, "starred": True, **self._listed()}},
                {"$sort": {"createdAt": -1}},
                {"$project": _SUMMARY_PROJECTION},
            ],
            ConversationSummary,
        )

    async def list_active_summaries(
        self, user_id: str, *, skip: int, limit: int
    ) -> list[ConversationSummary]:
        """Paginated active conversation summaries for the sidebar, newest first."""
        return await self._aggregate(
            [
                {"$match": self._active_filter(user_id)},
                {"$sort": {"createdAt": -1}},
                {"$skip": skip},
                {"$limit": limit},
                {"$project": _SUMMARY_PROJECTION},
            ],
            ConversationSummary,
        )

    async def count_active(self, user_id: str) -> int:
        """How many active (non-starred, non-bot) conversations the user has."""
        return await self._count(self._active_filter(user_id))

    async def count_non_onboarding(self, user_id: str) -> int:
        """Real (non-onboarding) conversations for a user — the chat-usage signal.

        Excludes onboarding demo conversations."""
        return await self._count(
            {
                "user_id": user_id,
                "is_onboarding_demo": {"$ne": True},
                # A tracked todo's chat is its runs' log, not a chat the user had.
                "todo_id": None,
            }
        )

    async def has_sent_message(self, user_id: str) -> bool:
        """Whether the user has ever sent a message, from any surface.

        Workflow-execution threads also carry user messages (the workflow's
        own prompt), so system-generated conversations are excluded — the
        signal is a human typing, not an automation running.
        """
        sent = await self._first_entry(
            user_id,
            {"kind": EntryKind.USER_MESSAGE.value},
            excluding={"is_system_generated": True},
        )
        return sent is not None

    async def owned_ids(self, user_id: str, conversation_ids: Sequence[str]) -> set[str]:
        """Which of these conversation ids the user owns."""
        return set(
            await self._distinct(
                "conversation_id",
                {"user_id": user_id, "conversation_id": {"$in": list(conversation_ids)}},
            )
        )

    async def exists(self, conversation_id: str, *, user_id: str) -> bool:
        """Whether the user owns a conversation with this id."""
        return await self._count({"conversation_id": conversation_id, "user_id": user_id}) > 0

    # ---- conversation-level writes (bump updatedAt) ----

    async def set_starred(self, conversation_id: str, *, user_id: str, starred: bool) -> bool:
        """Set the conversation's starred flag."""
        return await self._set_fields(conversation_id, user_id, {"starred": starred})

    async def set_description(
        self, conversation_id: str, *, user_id: str, description: str
    ) -> bool:
        """Set the conversation's summary description."""
        return await self._set_fields(conversation_id, user_id, {"description": description})

    async def set_unread(self, conversation_id: str, *, user_id: str, unread: bool) -> bool:
        """Set the conversation's unread flag."""
        return await self._set_fields(conversation_id, user_id, {"is_unread": unread})

    async def set_workflow_binding(
        self, conversation_id: str, *, user_id: str, workflow_id: str, workflow_title: str
    ) -> bool:
        """Bind an existing conversation to a workflow (source + metadata); does not advance updatedAt."""
        matched = await self._apply_raw_update_unfetched(
            {"conversation_id": conversation_id},
            {
                "$set": {
                    "source": ConversationSource.WORKFLOW_SYSTEM.value,
                    "metadata": {
                        "workflow_id": workflow_id,
                        "workflow_title": workflow_title,
                        "created_by": ConversationSource.WORKFLOW_SYSTEM.value,
                    },
                }
            },
            extra_filter={"user_id": user_id},
        )
        return matched > 0

    # ---- the entry log: append, flush, read ----

    async def flush_outbox(self, conversation_id: str, *, user_id: str) -> None:
        """Copy every outbox entry into conversation_entries, then drop it from the head: insert first, always."""
        head = {"conversation_id": conversation_id, "user_id": user_id}
        with store_errors("flush"):  # pragma: no mutate — error label only
            # The projection only trims the read: the head model ignores every other field.
            raw = await self._raw_collection().find_one(head, _OUTBOX_FIELDS)  # pragma: no mutate
        outbox = ConversationHead.model_validate(raw).outbox if raw else {}
        await self._flush(conversation_id, user_id, list(outbox.values()))

    async def _flush(
        self, conversation_id: str, user_id: str, staged: Sequence[StoredEntry]
    ) -> None:
        """Write staged into conversation_entries in one bulk write, then drop what it wrote from the outbox in one update.

        An entry staged again at a newer revision meanwhile stays for the next flush.
        """
        if not staged:
            return
        head = {"conversation_id": conversation_id, "user_id": user_id}
        with store_errors("flush"):  # pragma: no mutate — error label only
            await self._write_entries(staged)
            dropped = await self._raw_collection().update_one(head, [_drop_flushed(staged)])
            if not dropped.matched_count:
                # The conversation was deleted while this flush ran: take back what it inserted.
                await self._sibling_collection(CONVERSATION_ENTRIES_COLLECTION).delete_many(
                    {
                        "user_id": user_id,
                        "conversation_id": conversation_id,
                        "seq": {"$in": [entry.seq for entry in staged]},
                    }
                )

    async def artifacts_state(
        self, conversation_id: str, *, user_id: str
    ) -> tuple[list[ArtifactRegistryEntry], bool]:
        """Return the artifact registry and whether a recreation still owes it a seed from disk."""
        document = await self._find_one({"conversation_id": conversation_id, "user_id": user_id})
        if document is None:
            return [], False
        return list(document.artifacts), document.artifacts_unseeded

    async def list_artifacts(
        self, conversation_id: str, *, user_id: str
    ) -> list[ArtifactRegistryEntry]:
        """Return the conversation's artifact registry, or an empty list when it has none."""
        entries, _ = await self.artifacts_state(conversation_id, user_id=user_id)
        return entries

    async def set_artifacts(
        self, conversation_id: str, *, user_id: str, entries: Sequence[ArtifactRegistryEntry]
    ) -> None:
        """Replace the conversation's artifact registry and clear its unseeded mark; the list row and updatedAt are untouched."""
        owned = {"conversation_id": conversation_id, "user_id": user_id}
        update: dict[str, dict[str, object]] = {
            "$set": {"artifacts": list(entries)},
            "$unset": {"artifacts_unseeded": ""},
        }
        await self._apply_raw_update_unfetched(owned, update)

    async def mark_artifacts_unseeded(self, conversation_id: str, *, user_id: str) -> None:
        """Record that the registry could not be read from disk, so the next finished work seeds it instead of carding."""
        owned = {"conversation_id": conversation_id, "user_id": user_id}
        await self._apply_raw_update_unfetched(owned, {"$set": {"artifacts_unseeded": True}})

    # ---- targeted / projected reads ----

    async def get(self, doc_id: str, *, user_id: str) -> StoredConversation | None:
        """Read the conversation with its newest page of entries."""
        heads = await self._read_heads({"conversation_id": doc_id, "user_id": user_id})
        if not heads:
            return None
        return await self._with_page(heads[0])

    async def read_entries_before(
        self, conversation_id: str, *, user_id: str, before_seq: int, limit: int
    ) -> LogPage | None:
        """Read the page of entries before before_seq; None for a missing conversation."""
        heads = await self._read_heads({"conversation_id": conversation_id, "user_id": user_id})
        if not heads:
            return None
        return await self._page(heads[0], before_seq=before_seq, limit=limit)

    async def get_source(self, conversation_id: str, *, user_id: str) -> ConversationSource | None:
        """Return the conversation's source, or None when it doesn't exist."""
        row = await self._find_one_projected(
            {"conversation_id": conversation_id, "user_id": user_id},
            {"_id": 0, "source": 1},
            _SourceRow,
        )
        return None if row is None else row.source

    async def connected_app_grant_id(self, conversation_id: str, *, user_id: str) -> str | None:
        """Return the grant of the connected app that opened the conversation; None when none did or it doesn't exist."""
        row = await self._find_one_projected(
            {"conversation_id": conversation_id, "user_id": user_id},
            {"_id": 0, "connected_app_grant_id": 1},  # pragma: no mutate
            _ConnectedAppGrantRow,
        )
        return None if row is None else row.connected_app_grant_id

    async def list_bot_replies_since(
        self, user_id: str, since: datetime, *, limit: int
    ) -> list[BotReplyRow]:
        """Return the newest limit messages the user sent on a bot platform after since, newest first.

        The briefing engine's reply-sync read.
        """
        said = {
            "kind": EntryKind.USER_MESSAGE.value,
            "surface": {"$in": _BOT_SOURCE_VALUES},
            "at": {"$gt": since},
        }
        rows = await self._find_entries(user_id, said)
        newest_first = [row.logged.entry for row in reversed(rows)][:limit]
        return [
            BotReplyRow(source=entry.surface.value, text=entry.text)
            for entry in newest_first
            if isinstance(entry, UserMessage)
        ]

    async def get_recent_follow_up_actions(
        self, user_id: str, conversation_id: str, *, window: int
    ) -> list[str]:
        """Return the follow-up actions GAIA's newest window messages offered, deduped in first-seen order.

        The generator reads them so it does not repeat a suggestion.
        """
        heads = await self._read_heads({"conversation_id": conversation_id, "user_id": user_id})
        if not heads:
            return []
        gaia_said = EntryWindow(limit=window, kinds=_FOLLOW_UP_KINDS)
        [(_, stored)] = await self._union_for(heads, gaia_said)
        seen: list[str] = []
        for logged in map(logged_of, stored):
            entry = logged.entry
            if isinstance(entry, Reply | Notice):
                for action in entry.follow_up_actions:
                    if action not in seen:
                        seen.append(action)
        return seen

    async def owner_ids(self, conversation_id: str) -> set[str]:
        """Every user holding a conversation under this id; more than one means they share its agent thread."""
        return set(await self._distinct("user_id", {"conversation_id": conversation_id}))

    async def is_system_generated(self, conversation_id: str) -> bool:
        """Whether GAIA created this conversation itself (workflow/email/reminder runs).

        Passive memory ingestion asks before learning from a transcript: a
        workflow execution is GAIA talking to itself, and its "user" turn is a
        generated instruction, not a disclosure by the person.
        """
        row = await self._find_one_projected(
            {"conversation_id": conversation_id},
            {"_id": 0, "is_system_generated": 1},
            _SystemGeneratedRow,
        )
        return bool(row and row.is_system_generated)

    async def is_workflow_execution(self, conversation_id: str) -> bool:
        """Whether this is the conversation a workflow's runs execute in.

        Narrower than is_system_generated: email and reminder runs are
        system-generated too, and the workflow thread reset must not touch them.
        """
        row = await self._find_one_projected(
            {"conversation_id": conversation_id},
            {"_id": 0, "is_system_generated": 1, "system_purpose": 1},
            _SystemGeneratedRow,
        )
        return bool(
            row
            and row.is_system_generated
            and row.system_purpose == SystemPurpose.WORKFLOW_EXECUTION
        )

    async def find_owner_of_message(self, user_id: str, reply_id: str) -> str | None:
        """Return the conversation id owning GAIA's reply with this id."""
        found = await self._first_entry(
            user_id, {"kind": EntryKind.REPLY.value, "reply_id": reply_id}
        )
        return None if found is None else found.conversation_id

    async def find_user_message(
        self, user_id: str, conversation_id: str, message_id: str
    ) -> UserMessage | None:
        """Return the user message with this id in the user's conversation."""
        found = await self._first_entry(
            user_id,
            {
                "kind": EntryKind.USER_MESSAGE.value,
                "conversation_id": conversation_id,
                "id": message_id,
            },
        )
        entry = None if found is None else found.logged.entry
        return entry if isinstance(entry, UserMessage) else None

    async def find_workflow_conversation_id(self, user_id: str, workflow_id: str) -> str | None:
        """Return the id of the system-generated conversation a workflow's runs execute in."""
        row = await self._find_one_projected(
            {
                "user_id": user_id,
                "is_system_generated": True,
                "system_purpose": SystemPurpose.WORKFLOW_EXECUTION.value,
                "metadata.workflow_id": workflow_id,
            },
            # Equivalent under mutation: any truthy flag projects the field, and the row ignores _id.
            {"_id": 0, "conversation_id": 1},  # pragma: no mutate
            _ConversationIdRow,
        )
        return None if row is None else row.conversation_id

    async def find_system_conversation(
        self, user_id: str, purpose: SystemPurpose
    ) -> ConversationDocument | None:
        """Return the user's one system-generated conversation for a purpose, if it exists."""
        # One conversation per purpose, so heads[0] is it whatever the limit.
        heads = await self._read_heads(  # pragma: no mutate
            {"user_id": user_id, "is_system_generated": True, "system_purpose": purpose.value},
            limit=1,
        )
        return self._to_model(heads[0].fields) if heads else None

    async def recent_for_user(self, user_id: str, *, limit: int) -> list[StoredConversation]:
        """Return the user's most recent conversations, each with its newest page of entries."""
        heads = await self._read_heads({"user_id": user_id}, sort={"createdAt": -1}, limit=limit)
        return list(await asyncio.gather(*(self._with_page(head) for head in heads)))

    async def find_todo_conversation_id(self, user_id: str, todo_id: str) -> str | None:
        """Return the id of the chat bound to a tracked todo, or None before its first open or run."""
        row = await self._find_one_projected(
            {"user_id": user_id, **_todo_binding(todo_id)},
            # Equivalent under mutation: any truthy flag projects the field, and the row ignores _id.
            {"_id": 0, "conversation_id": 1},  # pragma: no mutate
            _ConversationIdRow,
        )
        return None if row is None else row.conversation_id

    async def get_todo_id(self, conversation_id: str, *, user_id: str) -> str | None:
        """Return the tracked todo this conversation belongs to, or None for any other chat."""
        row = await self._find_one_projected(
            {"conversation_id": conversation_id, "user_id": user_id},
            # Equivalent under mutation: any truthy flag projects the field, and the row ignores _id.
            {"_id": 0, "todo_id": 1},  # pragma: no mutate
            _TodoBindingRow,
        )
        return None if row is None else row.todo_id

    async def create(self, doc: ConversationDocument) -> StoredConversation:
        """Insert the conversation's head at an empty log.

        conversation_id is unique across every user: an id this user already holds raises
        ConversationAlreadyExistsError (a concurrent first send lost the race), one another
        user holds raises ConversationIdTakenError.
        """
        head = doc.model_dump(exclude={"id"}, exclude_none=True)
        head[LOG_HEAD_FIELD] = 0
        if doc.artifacts_unseeded:
            # Excluded from the model dump so it never reaches a client, but the owed
            # seed must be durable in this same insert: a crash before adoption would
            # otherwise leave the empty registry looking seeded.
            head["artifacts_unseeded"] = True
        key = {"user_id": doc.user_id, "conversation_id": doc.conversation_id}
        with store_errors("create"):  # pragma: no mutate — error label only
            if not await self._raw_collection().count_documents(key):
                await self._sibling_collection(CONVERSATION_ENTRIES_COLLECTION).delete_many(key)
        try:
            await self._raw_collection().insert_one(head)
        except DuplicateKeyError as e:
            await self._raise_held(doc, e)
        created = await self.get(doc.conversation_id, user_id=doc.user_id)
        if created is None:
            # pragma: no mutate start — error text only
            raise ConversationStoreError(message="inserted conversation could not be read back")
            # pragma: no mutate end
        return created

    async def try_create(self, doc: ConversationDocument) -> bool:
        """Insert the conversation; False when a unique index already holds its key.

        The partial unique index on (user_id, todo_id) admits one chat per tracked
        todo, so the loser of a creation race learns it here instead of duplicating it.
        """
        try:
            await self.create(doc)
        except (DuplicateKeyError, ConversationAlreadyExistsError):
            return False
        return True

    async def _raise_held(self, doc: ConversationDocument, error: DuplicateKeyError) -> None:
        """Say who already holds doc's conversation id; re-raise when another unique key refused it."""
        with store_errors("create"):  # pragma: no mutate — error label only
            holder = await self._raw_collection().find_one(
                {"conversation_id": doc.conversation_id},
                # Any truthy value includes a field, and the owner row ignores _id.
                {"_id": 0, "conversation_id": 1, "user_id": 1},  # pragma: no mutate
            )
        meta: dict[str, object] = {"conversation_id": doc.conversation_id}
        if holder is None:
            raise error
        if _ConversationOwnerRow.model_validate(holder).user_id != doc.user_id:
            raise ConversationIdTakenError(
                message=f"conversation id {doc.conversation_id} belongs to another user",
                meta=meta,
            ) from error
        raise ConversationAlreadyExistsError(
            message=f"conversation {doc.conversation_id} already exists", meta=meta
        ) from error

    async def delete(self, doc_id: str, *, user_id: str) -> bool:
        """Delete the conversation and every one of its entries."""
        return bool(await self._delete_conversations({"conversation_id": doc_id}, user_id))

    async def delete_for_todos(self, user_id: str, todo_ids: Sequence[str]) -> list[str]:
        """Delete the chats bound to these todos, returning their ids for checkpoint cleanup."""
        return await self._delete_conversations(_todo_chats(user_id, todo_ids), user_id)

    async def retitle_todo_chats(
        self, user_id: str, todo_ids: Sequence[str], description: str
    ) -> None:
        """Give the chats bound to these todos their todo's new title."""
        for conversation_id in await self._distinct(
            "conversation_id", _todo_chats(user_id, todo_ids)
        ):
            await self._set_fields(conversation_id, user_id, {"description": description})

    async def find_updated_since(
        self, user_id: str, items: list[ConversationSyncItem]
    ) -> list[StoredConversation]:
        """Batch-fetch conversations updated since each item's last-seen timestamp, with their newest entries.

        A missing/unparseable timestamp includes that conversation unconditionally.
        """
        conditions: list[dict[str, object]] = []
        for item in items:
            condition: dict[str, object] = {
                "user_id": user_id,
                "conversation_id": item.conversation_id,
            }
            if item.last_updated:
                try:
                    cutoff = datetime.fromisoformat(item.last_updated)
                    condition["$or"] = [
                        {"updatedAt": {"$gt": cutoff}},
                        {"updatedAt": {"$exists": False}},
                    ]
                except (ValueError, AttributeError):
                    pass
            conditions.append(condition)
        if not conditions:
            return []
        heads = await self._read_heads({"$or": conditions})
        return list(await asyncio.gather(*(self._with_page(head) for head in heads)))

    # ---- search / pinned ----

    async def list_pinned_messages(self, user_id: str) -> list[ConversationMessageHit]:
        """Every pinned message across the user's conversations."""
        pinned = {"pinned": True, "kind": {"$in": sorted(PINNABLE_KINDS)}}
        return await self._hits(user_id, await self._find_entries(user_id, pinned))

    async def search(self, user_id: str, *, pattern: str) -> ConversationSearchResults:
        """Regex search across message responses and conversation descriptions.

        pattern is treated as a literal — the caller passes an escaped query.
        """
        regex = {"$regex": pattern, "$options": "i"}
        # A tracked todo's chat is reached from its todo, never from search.
        todo_chat = {"todo_id": {"$type": "string"}}
        texts = {"text": regex, "kind": {"$in": sorted(TEXT_KINDS)}}
        found = await self._find_entries(user_id, texts, excluding=todo_chat)
        described = await self._aggregate(
            [
                {"$match": {"user_id": user_id, "todo_id": None, "description": regex}},
                {
                    "$project": {
                        # Equivalent under mutation: the hit model ignores _id.
                        "_id": 0,  # pragma: no mutate
                        "conversation_id": 1,
                        "description": 1,
                    }
                },
            ],
            ConversationDescriptionHit,
        )
        return ConversationSearchResults(
            messages=await self._hits(user_id, found), conversations=described
        )

    # ---- bulk deletes / maintenance sweeps ----

    async def delete_all_for_user(self, user_id: str) -> list[str]:
        """Delete every conversation for a user, returning the deleted ids.

        Callers use the ids to clean up the (non-user-scoped) checkpoint threads.
        """
        return await self._delete_conversations({}, user_id)

    async def delete_all_chats_for_user(self, user_id: str) -> list[str]:
        """Delete the user's chats, keeping each tracked todo's, which goes only with its todo."""
        return await self._delete_conversations({"todo_id": None}, user_id)

    async def delete_if_never_written(self, conversation_id: str, *, user_id: str) -> bool:
        """Delete the conversation only while no entry was ever committed to it, outbox included."""
        never_written = {"conversation_id": conversation_id, "log_head": {"$in": [0, None]}}
        return bool(await self._delete_conversations(never_written, user_id))

    async def delete_onboarding_demos(self, user_id: str) -> int:
        """Delete the user's onboarding-demo conversations."""
        return len(await self._delete_conversations({"is_onboarding_demo": True}, user_id))

    async def all_conversation_ids(self) -> list[str]:
        """Every live conversation id across all users — the checkpoint orphan sweep's source of truth.

        Intentionally unscoped (a maintenance sweep).
        """
        return await self._distinct("conversation_id")

    async def owners_of(self, conversation_ids: Sequence[str]) -> dict[str, str]:
        """Map each existing conversation id to its owner's user id.

        Intentionally unscoped (a maintenance migration that has ids but no user).
        """
        rows = await self._aggregate(
            [
                {"$match": {"conversation_id": {"$in": list(conversation_ids)}}},
                {"$project": {"_id": 0, "conversation_id": 1, "user_id": 1}},
            ],
            _ConversationOwnerRow,
        )
        return {row.conversation_id: row.user_id for row in rows}

    # ---- internal helpers ----

    def _to_model(self, raw: Mapping[str, object]) -> ConversationDocument:
        return super()._to_model(head_fields(raw))

    def _announce_row_changed(self, conversation_id: str, user_id: str) -> None:
        """Tell the user's clients a conversation's list row changed, once its write committed, off the writer's path."""
        spawn_logged_task(
            "conversation_list_push",
            websocket_manager.announce(
                user_id,
                {"type": CONVERSATION_LIST_CHANGED_EVENT, "conversation_id": conversation_id},
            ),
            conversation_id=conversation_id,
        )

    def _spawn_flush(
        self, conversation_id: str, user_id: str, staged: Sequence[StoredEntry]
    ) -> None:
        """Flush what the caller staged and read still unflushed, once a reply being shown has opened."""
        spawn_logged_task(
            "conversation_flush",
            self._flush_after_reply_shown(conversation_id, user_id, staged),
            conversation_id=conversation_id,
        )

    async def _flush_after_reply_shown(
        self, conversation_id: str, user_id: str, staged: Sequence[StoredEntry]
    ) -> None:
        await after_reply_shown()
        await self._flush(conversation_id, user_id, staged)

    async def _read_heads(
        self,
        match: Mapping[str, object],
        *,
        sort: Mapping[str, int] | None = None,
        limit: int = 0,
    ) -> list[Head]:
        """Read heads without their embedded arrays."""
        pipeline: list[Mapping[str, object]] = [{"$match": dict(match)}]
        if sort:
            pipeline.append({"$sort": dict(sort)})
        if limit:
            pipeline.append({"$limit": limit})
        pipeline += [AWAITING_APPROVAL_STAGE, DROP_EMBEDDED_STAGE]
        with store_errors("head read"):
            raws = await self._raw_collection().aggregate(pipeline).to_list(length=None)
        return [head_from_raw(raw) for raw in raws]

    async def _read_head_for_append(
        self, conversation_id: str, user_id: str, ids: Sequence[str]
    ) -> Head | None:
        """Read the head and which of ids the collection already holds, in one round trip, head first.

        The $lookup runs after its head is read, so an entry flushed out of the outbox in
        between is still seen in the collection.
        """
        entries = self._sibling_collection(CONVERSATION_ENTRIES_COLLECTION).name
        pipeline = head_with_existing(conversation_id, user_id, ids, entries_collection=entries)
        with store_errors("head read"):  # pragma: no mutate — error label only
            raws = await self._raw_collection().aggregate(pipeline).to_list(length=None)
        return head_from_raw(raws[0]) if raws else None

    async def _write_entries(self, entries: Sequence[StoredEntry]) -> None:
        """Insert each entry, or replace its older revision; a seq already holding another entry is a bug."""
        collection = self._sibling_collection(CONVERSATION_ENTRIES_COLLECTION)
        try:
            await collection.bulk_write([_entry_write(entry) for entry in entries], ordered=False)
        except BulkWriteError as exc:
            for error in BulkWriteDetails.model_validate(exc.details).write_errors:
                entry = entries[error.index]
                if error.code != _DUPLICATE_KEY_CODE:
                    raise
                # The upsert found this seq taken: by this entry (flushed before, or newer), or a conflict.
                # The projection only trims the read: the key model ignores every other field.
                stored = await collection.find_one(
                    at_its_seq(entry), _ENTRY_KEY_FIELDS
                )  # pragma: no mutate
                if not is_same_entry(stored, entry):
                    raise ConversationStoreError(
                        message="an outbox entry conflicts with a stored entry",
                        why=str(error.errmsg),
                    ) from exc

    async def _page(self, head: Head, *, before_seq: int | None, limit: int) -> LogPage:
        """Read the newest limit entries before before_seq, reaching back to every opener they complete."""
        [(_, stored)] = await self._union_for(
            [head], EntryWindow(before_seq=before_seq, limit=limit)
        )
        page = await self._with_openers(head, [logged_of(entry) for entry in stored])
        older = bool(page) and await self._holds_before(head, page[0].seq)
        return LogPage(
            entries=[
                EntryFrame(seq=logged.seq, at=logged.at, entry=logged.entry) for logged in page
            ],
            state=state_frame(current_state(head.document)),
            has_older=older,
            cursor=page[0].seq if older else None,
        )

    async def _with_openers(
        self,
        head: Head,
        page: list[LoggedEntry],
        running: Sequence[str] = (),
        replying: str | None = None,
    ) -> list[LoggedEntry]:
        """Extend page back until it holds the opener of everything it completes, of running and of replying, that the log has."""
        while page:
            missing = openers_outside(page, running, replying)
            if not missing:
                return page
            # Both only narrow the read: an opener is the earliest entry naming it, before the page.
            named = EntryWindow(  # pragma: no mutate
                before_seq=page[0].seq, named=missing, kinds=OPENER_KINDS
            )
            [(_, openers)] = await self._union_for([head], named)
            if not openers:
                return page
            span = EntryWindow(after_seq=openers[0].seq - 1, before_seq=page[0].seq)
            [(_, earlier)] = await self._union_for([head], span)
            page = [*(logged_of(entry) for entry in earlier), *page]
        return page

    async def _holds_before(self, head: Head, seq: int) -> bool:
        # Any limit, or none, holds an entry exactly when one exists; one is the cheapest read.
        window = EntryWindow(before_seq=seq, limit=1)  # pragma: no mutate
        [(_, stored)] = await self._union_for([head], window)
        return bool(stored)

    async def _hits(self, user_id: str, rows: Sequence[StoredRow]) -> list[ConversationMessageHit]:
        """Project cross-conversation rows one message apiece, with their settles and quotes."""

        async def lookup(ids: Sequence[str], reply_ids: Sequence[str]) -> list[StoredRow]:
            return await self._related_rows(user_id, ids, reply_ids)

        beside = await read_beside(rows, lookup)
        related: dict[str, list[LoggedEntry]] = {}
        for row in [*rows, *beside]:
            related.setdefault(row.conversation_id, []).append(row.logged)
        return [
            ConversationMessageHit(conversation_id=row.conversation_id, item=item)
            for row in rows
            if (
                item := text_item(
                    row.conversation_id, row.logged, related[row.conversation_id], FILE_LINKS
                )
            )
            is not None
        ]

    async def _related_rows(
        self, user_id: str, ids: Sequence[str], reply_ids: Sequence[str]
    ) -> list[StoredRow]:
        named = [{"id": {"$in": list(ids)}}, {"reply_id": {"$in": list(reply_ids)}}]
        return await self._find_entries(
            user_id, {"kind": {"$in": sorted(RELATED_KINDS)}, "$or": named}
        )

    async def _union_for(
        self, heads: Sequence[Head], window: EntryWindow
    ) -> list[tuple[Head, list[StoredEntry]]]:
        """Union each head's outbox with its collection entries, up to the log_head the head read saw."""
        if not heads:
            return []
        # Log entries share the seq space, so only a read per head can bound its newest limit messages.
        batches = [[head] for head in heads] if window.limit else [list(heads)]
        reads = await asyncio.gather(*(self._stored_rows(batch, window) for batch in batches))
        return union_with_outboxes(heads, [row for read in reads for row in read], window)

    async def _stored_rows(
        self, heads: Sequence[Head], window: EntryWindow
    ) -> list[dict[str, object]]:
        """Read the collection's entries in window for heads, newest first."""
        clauses = [
            {
                "user_id": head.user_id,
                "conversation_id": head.conversation_id,
                "seq": window.seq_range(head.log_head),
                **window.clauses(),
            }
            for head in heads
        ]
        cursor = (
            self._sibling_collection(CONVERSATION_ENTRIES_COLLECTION)
            .find({"$or": clauses})
            .sort(_NEWEST_FIRST)
        )
        # pragma: no mutate start — the limit only spares reading rows take() drops
        if window.limit:
            cursor = cursor.limit(window.limit)
        # pragma: no mutate end
        with store_errors("entry read"):  # pragma: no mutate — error label only
            return await cursor.to_list(length=None)

    async def _find_entries(
        self,
        user_id: str,
        match: Mapping[str, object],
        *,
        excluding: Mapping[str, object] | None = None,
        limit: int = 0,
    ) -> list[StoredRow]:
        """Log entries matching match across the user's conversations, outboxes first, then the collection.

        excluding names the heads whose entries never count; limit bounds the collection
        read for callers that need only whether one exists. Only entries under a live head
        count.
        """
        with store_errors("entry search"):  # pragma: no mutate — error label only
            pending = await (
                self._raw_collection()
                .aggregate(outbox_entries_matching(user_id, match, excluding=excluding))
                .to_list(length=None)
            )
            # An entry still in an outbox is newer than any stored copy of it, matching or not.
            revised = await (
                self._raw_collection()
                .aggregate(
                    [
                        # Every head: an excluded head's stored entries never count anyway.
                        *outbox_entries_matching(user_id, {}, excluding=None),
                        {
                            "$project": {
                                # Equivalent under mutation: any truthy value includes, and EntryAddress ignores _id.
                                "_id": 0,  # pragma: no mutate
                                "conversation_id": 1,  # pragma: no mutate
                                "seq": 1,  # pragma: no mutate
                            }
                        },
                    ]
                )
                .to_list(length=None)
            )
            stored = stored_entries_matching(
                user_id,
                match,
                excluding=excluding,
                heads_collection=self._raw_collection().name,
                limit=limit,
            )
            rows = await (
                self._sibling_collection(CONVERSATION_ENTRIES_COLLECTION)
                .aggregate(stored)
                .to_list(length=None)
            )
        staged = {EntryAddress.model_validate(row).key for row in revised}
        found: dict[tuple[str, int], StoredRow] = {}
        for raw in pending:
            row = stored_row(raw)
            found[(row.conversation_id, row.logged.seq)] = row
        for raw in rows:
            row = stored_row(raw)
            key = (row.conversation_id, row.logged.seq)
            if key not in staged:
                found[key] = row
        return sorted(found.values(), key=lambda row: (row.logged.at, row.logged.seq))

    async def _first_entry(
        self,
        user_id: str,
        match: Mapping[str, object],
        *,
        excluding: Mapping[str, object] | None = None,
    ) -> StoredRow | None:
        """Return one log entry matching match across the user's conversations, or None."""
        # pragma: no mutate start — limit only bounds a read whose callers ask whether one exists
        found = await self._find_entries(user_id, match, excluding=excluding, limit=1)
        # pragma: no mutate end
        return found[0] if found else None

    async def _delete_conversations(self, match: Mapping[str, object], user_id: str) -> list[str]:
        """Delete the user's conversations matching match and their entries, returning their ids.

        Heads, entries and the result are the one set read up front, so a chat created
        meanwhile is neither deleted nor left without its entries.
        """
        ids = await self._distinct("conversation_id", {"user_id": user_id, **match})
        if not ids:
            return []
        these = {"user_id": user_id, "conversation_id": {"$in": ids}}
        with store_errors("delete"):  # pragma: no mutate — error label only
            # Entries first: a delete that dies between the two leaves the head, which the user can
            # delete again, never entries a later head under the same id would inherit.
            await self._sibling_collection(CONVERSATION_ENTRIES_COLLECTION).delete_many(these)
            await self._raw_collection().delete_many({**match, **these})
        return ids

    async def _with_page(self, head: Head) -> StoredConversation:
        page = await self._page(head, before_seq=None, limit=CONVERSATION_READ_LIMIT)
        return StoredConversation.model_validate(
            {**dict(self._to_model(head.fields)), **dict(page)}
        )

    def _listed(self) -> dict[str, object]:
        # Bot conversations live on their platform and a tracked todo's chat on its
        # todo: neither is listed. {todo_id: None} matches a null AND a missing field.
        return {"source": {"$nin": _BOT_SOURCE_VALUES}, "todo_id": None}

    def _active_filter(self, user_id: str) -> dict[str, object]:
        # Background runs stay out of the sidebar unless their work awaits the user's approval
        # (its card is the only way to reach it). Sourceless legacy rows match $ne
        # and stay visible; {starred: null} matches a null AND a missing starred.
        return {
            "user_id": user_id,
            "$and": [
                {
                    "$or": [
                        {"starred": False},
                        {"starred": None},
                    ]
                },
                {
                    "$or": [
                        {"source": {"$ne": ConversationSource.BACKGROUND.value}},
                        {f"{STATE_FIELD}.work.pending_approvals.0": {"$exists": True}},
                    ]
                },
            ],
            **self._listed(),
        }

    async def _set_fields(
        self, conversation_id: str, user_id: str, fields: dict[str, object] | None = None
    ) -> bool:
        update: dict[str, dict[str, object]] = {"$currentDate": {"updatedAt": {"$type": "date"}}}
        if fields:
            update["$set"] = fields
        matched = await self._apply_raw_update_unfetched(
            {"conversation_id": conversation_id},
            update,
            extra_filter={"user_id": user_id},
        )
        if not matched:
            return False
        self._announce_row_changed(conversation_id, user_id)
        return True


conversation_repository = ConversationRepository()


async def read_beside(
    window: Sequence[StoredRow],
    lookup: Callable[[Sequence[str], Sequence[str]], Awaitable[list[StoredRow]]],
) -> list[StoredRow]:
    """Look up what the window needs, pass by pass, as each answer names more; never the same id twice."""
    related: list[StoredRow] = []
    asked: set[str] = set()
    logged = [row.logged for row in window]
    for _ in range(_BESIDE_PASSES):
        ids, reply_ids = (
            [name for name in names if name not in asked]
            for names in needed_beside(logged, [row.logged for row in related])
        )
        if not ids and not reply_ids:
            break
        asked |= {*ids, *reply_ids}
        related += await lookup(ids, reply_ids)
    return related


def _entry_write(
    entry: StoredEntry,
) -> UpdateOne | ReplaceOne[dict[str, object]]:
    """Upsert entry at its seq: once-only entries never overwrite, an amendable one replaces only its older revision."""
    if entry.revision is None:
        return UpdateOne(
            {**at_its_seq(entry), "id": entry.id}, {"$setOnInsert": entry.document()}, upsert=True
        )
    older = {**at_its_seq(entry), "id": entry.id, REVISION_FIELD: {"$lt": entry.revision}}
    return ReplaceOne(older, entry.document(), upsert=True)


def _drop_flushed(staged: Sequence[StoredEntry]) -> dict[str, object]:
    """Return the head update stage removing each staged entry from the outbox, unless restaged at another revision."""
    flushed = [_staged_as(entry) for entry in staged]
    kept = {
        "$filter": {
            "input": {"$objectToArray": {"$ifNull": [f"${OUTBOX_FIELD}", {}]}},
            "as": "staged",
            "cond": {"$not": [{"$or": flushed}]},
        }
    }
    return {"$set": {OUTBOX_FIELD: {"$arrayToObject": kept}}}


def _staged_as(entry: StoredEntry) -> dict[str, object]:
    """Match the outbox slot still holding entry as flushed: its seq, and for an amendable entry its revision."""
    at_seq: dict[str, object] = {"$eq": ["$$staged.k", str(entry.seq)]}
    if entry.revision is None:
        return at_seq
    return {"$and": [at_seq, {"$eq": [f"$$staged.v.{REVISION_FIELD}", entry.revision]}]}


def _todo_binding(todo_id: str) -> dict[str, object]:
    # $type keeps the query inside the binding index's partial filter; a bare equality is not, and scans.
    return {"todo_id": {"$eq": todo_id, "$type": "string"}}


def _todo_chats(user_id: str, todo_ids: Sequence[str]) -> dict[str, object]:
    return {"user_id": user_id, "todo_id": {"$in": list(todo_ids), "$type": "string"}}


def union_with_outboxes(
    heads: Sequence[Head], rows: Sequence[Mapping[str, object]], window: EntryWindow
) -> list[tuple[Head, list[StoredEntry]]]:
    """Union each head's outbox with the collection rows read for it, its newer copy winning, within window."""
    stored: dict[tuple[str, str], dict[int, StoredEntry]] = {}
    for entry in map(StoredEntry.model_validate, rows):
        committed_at(entry)
        stored.setdefault((entry.user_id, entry.conversation_id), {})[entry.seq] = entry
    result: list[tuple[Head, list[StoredEntry]]] = []
    for head in heads:
        union = dict(stored.get((head.user_id, head.conversation_id), {}))
        for seq, entry in head.outbox.items():
            if window.admits(entry, head.log_head):
                union[seq] = newest(union.get(seq), entry)
        result.append((head, window.take(union)))
    return result
