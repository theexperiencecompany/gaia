"""Repository for a conversation's head (the conversations table) and the reads of its entry log.

Identity is the business key conversation_id scoped to user_id. A head carries the log's runtime
columns (log_head, state, the step's epoch) beside what the conversation list shows; its entries
are conversation_entries rows, inserted only by the log's append in the transaction that moves
log_head, so every entry at or below a head's log_head is committed. A conversation reads as
pages of its entries (_page); only search and pins project entries into messages.

Uncached. The document keeps the camelCase pair clients read: createdAt reads created_at,
and updatedAt reads activity_at, which only the writes that change what the user
sees advance (updated_at, kept by the table's trigger, moves on every write).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from typing import ClassVar, Final, cast, override

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    cast as sql_cast,
    delete,
    exists,
    func,
    inspect,
    literal,
    or_,
    select,
    true,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import JSONPATH, insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.constants.browser import BROWSER_TASK_EVENT
from app.constants.chat import (
    CONVERSATION_READ_LIMIT,
    SEARCH_RESULT_LIMIT,
    SYNC_PAGE_READ_CONCURRENCY,
    TemporaryChat,
)
from app.constants.conversation import CONVERSATION_LIST_CHANGED_EVENT
from app.constants.outbox import DELETED_CHATS_PART
from app.core.websocket_manager import websocket_manager
from app.db.repositories.browser_tasks import browser_task_repository
from app.db.repositories.conversation_entries import (
    ENTRIES,
    ENTRY_COLUMNS,
    OPENER_KINDS,
    EntryWindow,
    current_state,
    logged_from_row,
    openers_outside,
)
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.files import file_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.conversations import SWEEP_DUE, ConversationEntryRow, ConversationRow
from app.db.unit_of_work import AfterCommit, current_unit, unit_of_work
from app.models.artifact_models import ArtifactRegistryEntry
from app.models.chat_models import (
    BOT_CONVERSATION_SOURCES,
    ConversationSource,
    ConversationSyncItem,
    SourceCategory,
    SystemPurpose,
)
from app.models.conversation_frame_models import EntryFrame, state_frame
from app.models.conversation_log_models import (
    PINNABLE_KINDS,
    TEXT_KINDS,
    ConversationState,
    EntryKind,
    LoggedEntry,
    Notice,
    Reply,
    UserMessage,
)
from app.models.conversation_models import (
    BotReplyRow,
    ConversationDescriptionHit,
    ConversationDocument,
    ConversationMessageHit,
    ConversationSearchResults,
    ConversationSummary,
    ConversationUpdate,
    LogPage,
    StoredConversation,
)
from app.models.outbox_models import DeletedChats, Owed
from app.services.conversation.screen import RELATED_KINDS, needed_beside, text_item
from app.utils.artifact_utils import FILE_LINKS
from app.utils.errors import ConversationAlreadyExistsError, ConversationIdTakenError
from shared.py.ids import new_object_id
from shared.py.wide_events import spawn_logged_task

_Head = ConversationRow
_HEAD_COLUMNS = inspect(_Head).columns
#: A quote, a settle's quote, an approval, its work: the longest chain a message reads beside it.
_BESIDE_PASSES = 4
_APP_SOURCE_VALUES: Final = [
    s.value for s in ConversationSource if SourceCategory.from_source(s) is SourceCategory.UI
]
#: The key of a user message's body that says a link sent it.
_FIRST_CONTACT: Final = "first_contact"
_BOT_SOURCE_VALUES: Final = [s.value for s in BOT_CONVERSATION_SOURCES]
#: The entries that carry follow-up actions: GAIA's replies and notices.
_FOLLOW_UP_KINDS: frozenset[str] = frozenset({EntryKind.REPLY, EntryKind.NOTICE})
_CREATED_AT = "created_at"
_ACTIVITY_AT = "activity_at"
_AWAITING = "awaiting_approval"
_TIMES: Final = frozenset({_CREATED_AT, _ACTIVITY_AT})


#: Every picture of a browser step in an entry's cards, those inside a subagent's group too.
# Only a browser card the server put there: a tool's own data may name anyone's picture.
_STEP_SCREENSHOTS = sql_cast(
    literal(f'$[*] ? (@.tool_name == "{BROWSER_TASK_EVENT}").data.screenshot'), JSONPATH
)


def _leftovers_owed(user_id: str, chats: Iterable[str], urls: Iterable[str]) -> list[Owed]:
    """Return the effects that delete what these chats leave, each small enough to end in one run."""
    parts = [
        *(
            DeletedChats(user_id=user_id, conversation_ids=list(some))
            for some in batched(chats, DELETED_CHATS_PART)
        ),
        *(
            DeletedChats(user_id=user_id, urls=list(some))
            for some in batched(urls, DELETED_CHATS_PART)
        ),
    ]
    # A row is deleted once, so its files are owed once, and no key ever needs to repeat.
    return [Owed(payload=part, key=new_object_id()) for part in parts]


@dataclass(frozen=True)
class Head:
    """A conversation head as the log reads it: the document and the log's runtime columns."""

    document: ConversationDocument
    log_head: int
    # The fold at log_head: the stored state, or the empty one before the first entry.
    state: ConversationState

    @property
    def conversation_id(self) -> str:
        return self.document.conversation_id

    @property
    def user_id(self) -> str:
        return self.document.user_id


@dataclass(frozen=True)
class StoredRow:
    """A stored log entry with the conversation it belongs to."""

    conversation_id: str
    logged: LoggedEntry


#: The entries a chat's turns are read from: a reply is one only once it is settled.
_TURN_KINDS = (
    EntryKind.USER_MESSAGE.value,
    EntryKind.REPLY.value,
    EntryKind.REPLY_SETTLED.value,
)


def head_is(conversation_id: str, user_id: str) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    """Match the user's head of this conversation."""
    return _Head.conversation_id == conversation_id, _Head.user_id == user_id


def entries_of(conversation_id: str, user_id: str) -> tuple[ColumnElement[bool], ...]:
    """Match the entries of the user's conversation."""
    return ENTRIES.conversation_id == conversation_id, ENTRIES.user_id == user_id


class ConversationRepository(
    UserScopedPostgresRepository[ConversationDocument, ConversationUpdate]
):
    """The conversations table repository (the chat hot path); uncached, see the module docstring."""

    table = ConversationRow
    document_model = ConversationDocument
    update_model = ConversationUpdate
    uses_object_id = True
    identity_field = "conversation_id"
    auto_stamp_timestamps = False
    composed_fields: ClassVar[frozenset[str]] = frozenset({"createdAt", "updatedAt", _AWAITING})

    # ---- conversation-list reads ----

    async def list_starred_summaries(self, user_id: str) -> list[ConversationSummary]:
        """Return the user's starred conversations (summaries, newest first)."""
        return await self._summaries(
            _Head.user_id == user_id, _Head.starred.is_(True), *self._listed()
        )

    async def list_active_summaries(
        self, user_id: str, *, skip: int, limit: int
    ) -> list[ConversationSummary]:
        """Paginated active conversation summaries for the sidebar, newest first."""
        return await self._summaries(*self._active(user_id), skip=skip, limit=limit)

    async def count_active(self, user_id: str) -> int:
        """How many active (non-starred, non-bot) conversations the user has."""
        return await self._count(*self._active(user_id))

    async def has_used_gaia(self, user_id: str) -> bool:
        """Whether the user has ever started something with GAIA, in its own apps or a chat app.

        Threads GAIA opens itself have a purpose. A linked chat app's chat has none, but opens
        with GAIA's greeting, so it counts once the user writes there: the text a link sends
        for them (first_contact) is not theirs.
        """
        wrote = exists().where(
            ENTRIES.conversation_id == _Head.conversation_id,
            ENTRIES.kind == EntryKind.USER_MESSAGE.value,
            ENTRIES.body[_FIRST_CONTACT].as_boolean().is_not(True),
        )
        return await self._exists(
            _Head.user_id == user_id,
            _Head.system_purpose.is_(None),
            or_(_Head.source.not_in(_BOT_SOURCE_VALUES), wrote),
        )

    async def count_non_onboarding(self, user_id: str) -> int:
        """Real (non-onboarding) conversations for a user, the chat-usage signal; a todo's chat is its runs' log."""
        return await self._count(
            _Head.user_id == user_id, _Head.is_onboarding_demo.is_(False), _Head.todo_id.is_(None)
        )

    async def has_sent_message(self, user_id: str) -> bool:
        """Whether the user has ever sent a message, from any surface.

        A workflow run's own prompt is a user message too, so system-generated conversations are
        excluded: the signal is a human typing, not an automation running.
        """
        sent = await self._find_entries(
            user_id,
            ENTRIES.kind == EntryKind.USER_MESSAGE.value,
            counted=_Head.system_purpose.is_(None),
            limit=1,
        )
        return bool(sent)

    async def owned_ids(self, user_id: str, conversation_ids: Sequence[str]) -> set[str]:
        """Which of these conversation ids the user owns."""
        return set(
            await self._distinct(
                "conversation_id",
                _Head.user_id == user_id,
                _Head.conversation_id.in_(list(conversation_ids)),
            )
        )

    async def ids_for_user(self, user_id: str) -> list[str]:
        """Every conversation id the user owns."""
        return await self._distinct("conversation_id", _Head.user_id == user_id)

    async def working_ids_for_user(self, user_id: str) -> list[str]:
        """Every conversation of the user's with an unanswered message or work still running."""
        return await self._distinct("conversation_id", _Head.user_id == user_id, SWEEP_DUE)

    async def image_urls_for_user(
        self, user_id: str, conversation_ids: Sequence[str] | None = None
    ) -> list[str]:
        """Return where the images the user's conversations show are stored, only these conversations' when named.

        An image made before the files table recorded them is named nowhere else.
        """
        url = func.jsonb_extract_path_text(ConversationEntryRow.body, "image", "url")
        where = [
            ConversationEntryRow.user_id == user_id,
            ConversationEntryRow.kind.in_((EntryKind.REPLY, EntryKind.WORK_FINISHED)),
            url.is_not(None),
        ]
        if conversation_ids is not None:
            where.append(ConversationEntryRow.conversation_id.in_(conversation_ids))
        rows = await self._scalars(select(url).where(*where).distinct())
        return [str(found) for found in rows]

    async def step_screenshot_urls(
        self, user_id: str, conversation_ids: Sequence[str] | None = None
    ) -> list[str]:
        """Return where the browser steps the user's conversations show keep their pictures, only these conversations' when named.

        The chat shows a step for good, while its task's row can be deleted from the user's history.
        """
        shown = func.jsonb_path_query(ConversationEntryRow.tool_data, _STEP_SCREENSHOTS)
        where = [
            ConversationEntryRow.user_id == user_id,
            ConversationEntryRow.tool_data.is_not(None),
        ]
        if conversation_ids is not None:
            where.append(ConversationEntryRow.conversation_id.in_(conversation_ids))
        rows = await self._scalars(select(shown).where(*where))
        return sorted({url for url in rows if isinstance(url, str)})

    async def chat_ids_for_user(self, user_id: str) -> list[str]:
        """Every conversation id the user owns but a tracked todo's own chat and the temporary ones."""
        return await self._distinct(
            "conversation_id",
            _Head.user_id == user_id,
            _Head.todo_id.is_(None),
            _Head.temporary.is_(None),
        )

    async def exists(self, conversation_id: str, *, user_id: str) -> bool:
        """Whether the user owns a conversation with this id."""
        return await self._exists(*head_is(conversation_id, user_id))

    # ---- conversation-level writes ----

    async def set_starred(self, conversation_id: str, *, user_id: str, starred: bool) -> bool:
        """Set the conversation's starred flag."""
        return await self._set_fields(conversation_id, user_id, {"starred": starred})

    async def set_description(
        self, conversation_id: str, *, user_id: str, description: str
    ) -> bool:
        """Set the conversation's summary description."""
        return await self._set_fields(conversation_id, user_id, {"description": description})

    async def mark_unread(self, conversation_id: str, *, user_id: str) -> bool:
        """Mark the conversation unread; False when it doesn't exist."""
        return await self._set_fields(conversation_id, user_id, {"is_unread": True})

    async def mark_read(self, conversation_id: str, *, user_id: str) -> bool:
        """Mark the conversation read; False when it already was, or doesn't exist."""
        return await self._set_fields(
            conversation_id, user_id, {"is_unread": False}, _Head.is_unread.is_(True)
        )

    async def unread_chat_title(self, conversation_id: str, *, user_id: str) -> str | None:
        """Return the title of an unread chat of GAIA's own apps; None once read, or for any other conversation."""
        found = await self._scalars(
            select(_Head.description).where(
                *head_is(conversation_id, user_id),
                _Head.is_unread.is_(True),
                _Head.source.in_(_APP_SOURCE_VALUES),
                _Head.system_purpose.is_(None),
                _Head.todo_id.is_(None),
            )
        )
        return str(found[0]) if found else None

    async def count_unread(self, user_id: str) -> int:
        """How many conversations in the user's list are unread, which the app icon shows."""
        return await self._count(
            _Head.user_id == user_id,
            _Head.is_unread.is_(True),
            or_(_Head.starred.is_(True), self._in_sidebar()),
            *self._listed(),
        )

    async def set_workflow_binding(
        self, conversation_id: str, *, user_id: str, workflow_id: str
    ) -> bool:
        """Bind an existing conversation to a workflow; does not advance its activity time."""
        # pragma: no mutate start — RETURNING NULL yields the same rows as RETURNING the id
        bound = await self._scalars(
            sql_update(_Head)
            .where(*head_is(conversation_id, user_id))
            .values(source=ConversationSource.WORKFLOW_SYSTEM.value, workflow_id=workflow_id)
            .returning(_Head.conversation_id)
        )
        # pragma: no mutate end
        return bool(bound)

    async def artifacts_state(
        self, conversation_id: str, *, user_id: str
    ) -> tuple[list[ArtifactRegistryEntry], bool]:
        """Return the artifact registry and whether a recreation still owes it a seed from disk."""
        document = await self._find_one(*head_is(conversation_id, user_id))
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
        """Replace the artifact registry and clear its unseeded mark; the list row and activity time are untouched."""
        await self._rowcount(
            sql_update(_Head)
            .where(*head_is(conversation_id, user_id))
            .values(
                artifacts=[dict(entry) for entry in entries],
                artifacts_unseeded=False,
            )
        )

    async def mark_artifacts_unseeded(self, conversation_id: str, *, user_id: str) -> None:
        """Record that the registry could not be read from disk, so the next finished work seeds it instead of carding."""
        await self._rowcount(
            sql_update(_Head)
            .where(*head_is(conversation_id, user_id))
            .values(artifacts_unseeded=True)
        )

    # ---- targeted reads ----

    @override
    async def get(self, doc_id: str, *, user_id: str) -> StoredConversation | None:
        """Read the conversation with its newest page of entries."""
        heads = await self._read_heads(*head_is(doc_id, user_id))
        if not heads:
            return None
        return await self._with_page(heads[0])

    async def read_entries_before(
        self, conversation_id: str, *, user_id: str, before_seq: int, limit: int
    ) -> LogPage | None:
        """Read the page of entries before before_seq; None for a missing conversation."""
        heads = await self._read_heads(*head_is(conversation_id, user_id))
        if not heads:
            return None
        return await self._page(heads[0], before_seq=before_seq, limit=limit)

    async def get_source(self, conversation_id: str, *, user_id: str) -> ConversationSource | None:
        """Return the conversation's source, or None when it doesn't exist."""
        found = await self._scalars(select(_Head.source).where(*head_is(conversation_id, user_id)))
        return ConversationSource(str(found[0])) if found else None

    async def log_head(self, conversation_id: str, *, user_id: str) -> int:
        """Return the number of the conversation's last log entry; 0 when it has none or doesn't exist."""
        found = await self._scalars(
            select(_Head.log_head).where(*head_is(conversation_id, user_id))
        )
        return int(str(found[0])) if found and found[0] is not None else 0

    async def connected_app_grant_id(self, conversation_id: str, *, user_id: str) -> str | None:
        """Return the grant of the connected app that opened the conversation; None when none did or it doesn't exist."""
        found = await self._scalars(
            select(_Head.connected_app_grant_id).where(*head_is(conversation_id, user_id))
        )
        return None if not found or found[0] is None else str(found[0])

    async def temporary_kind(self, conversation_id: str, *, user_id: str) -> TemporaryChat | None:
        """Return which kind of temporary chat this is; None for an ordinary one or none at all."""
        found = await self._scalars(
            select(_Head.temporary).where(*head_is(conversation_id, user_id))
        )
        return None if not found or found[0] is None else TemporaryChat(str(found[0]))

    async def list_bot_replies_since(
        self, user_id: str, since: datetime, *, limit: int
    ) -> list[BotReplyRow]:
        """Return the newest limit messages the user sent on a bot platform after since, newest first (the briefing's reply sync)."""
        # pragma: no mutate start — surface is generated from a user message's body, so only user messages match it
        rows = await self._find_entries(
            user_id,
            ENTRIES.kind == EntryKind.USER_MESSAGE.value,
            ENTRIES.surface.in_(_BOT_SOURCE_VALUES),
            ENTRIES.at > since,
            counted=_Head.temporary.is_(None),
            newest_first=True,
            limit=limit,
        )
        # pragma: no mutate end
        return [
            BotReplyRow(source=entry.surface.value, text=entry.text)
            for row in rows
            if isinstance(entry := row.logged.entry, UserMessage)
        ]

    async def get_recent_follow_up_actions(
        self, user_id: str, conversation_id: str, *, window: int
    ) -> list[str]:
        """Return the follow-up actions GAIA's newest window messages offered, deduped in first-seen order."""
        heads = await self._read_heads(*head_is(conversation_id, user_id))
        if not heads:
            return []
        said = await self._entries(heads[0], EntryWindow(limit=window, kinds=_FOLLOW_UP_KINDS))
        seen: list[str] = []
        for logged in said:
            if isinstance(entry := logged.entry, Reply | Notice):
                seen += [action for action in entry.follow_up_actions if action not in seen]
        return seen

    async def owner_ids(self, conversation_id: str) -> set[str]:
        """Every user holding a conversation under this id (at most one: the id is unique)."""
        return set(await self._distinct("user_id", _Head.conversation_id == conversation_id))

    async def is_system_generated(self, conversation_id: str) -> bool:
        """Whether GAIA created this conversation itself (workflow, email or reminder runs).

        Passive memory ingestion asks before learning from a transcript: a workflow run's "user"
        turn is a generated instruction, not a disclosure by the person.
        """
        return await self._exists(
            _Head.conversation_id == conversation_id, _Head.system_purpose.is_not(None)
        )

    async def is_workflow_execution(self, conversation_id: str) -> bool:
        """Whether this is the conversation a workflow's runs execute in (narrower than is_system_generated)."""
        return await self._exists(
            _Head.conversation_id == conversation_id,
            _Head.system_purpose == SystemPurpose.WORKFLOW_EXECUTION.value,
        )

    async def find_owner_of_message(self, user_id: str, reply_id: str) -> str | None:
        """Return the conversation id owning GAIA's reply with this id."""
        # pragma: no mutate start — reply_id is unique in its conversation and a settle names the same conversation, so neither the kind nor the limit changes the answer
        found = await self._find_entries(
            user_id,
            ENTRIES.kind == EntryKind.REPLY.value,
            ENTRIES.reply_id == reply_id,
            limit=1,
        )
        # pragma: no mutate end
        return found[0].conversation_id if found else None

    async def find_user_message(
        self, user_id: str, conversation_id: str, message_id: str
    ) -> UserMessage | None:
        """Return the user message with this id in the user's conversation."""
        # pragma: no mutate start — (conversation_id, entry_id) is unique, so neither the kind nor the limit changes the answer
        found = await self._find_entries(
            user_id,
            ENTRIES.kind == EntryKind.USER_MESSAGE.value,
            ENTRIES.conversation_id == conversation_id,
            ENTRIES.entry_id == message_id,
            limit=1,
        )
        # pragma: no mutate end
        entry = found[0].logged.entry if found else None
        return entry if isinstance(entry, UserMessage) else None

    async def turns_through(
        self, user_id: str, conversation_id: str, *, through: int, limit: int
    ) -> list[LoggedEntry]:
        """Return the last user messages and replies of their conversation up to the entry numbered through, in order."""
        last_few = (
            select(*ENTRY_COLUMNS)
            .where(
                ENTRIES.user_id == user_id,
                ENTRIES.conversation_id == conversation_id,
                ENTRIES.kind.in_(_TURN_KINDS),
                ENTRIES.seq <= through,
            )
            .order_by(ENTRIES.seq.desc())
            .limit(limit)
        )
        return [logged_from_row(row) for row in reversed(await self._rows(last_few))]

    async def find_workflow_conversation_id(self, user_id: str, workflow_id: str) -> str | None:
        """Return the id of the system-generated conversation a workflow's runs execute in."""
        # pragma: no mutate start — the workflow foreign key is owned (workflow_id, user_id), so its chats are the user's own; found[0] makes the limit moot
        found = await self._scalars(
            select(_Head.conversation_id)
            .where(
                _Head.user_id == user_id,
                _Head.system_purpose == SystemPurpose.WORKFLOW_EXECUTION.value,
                _Head.workflow_id == workflow_id,
            )
            .limit(1)
        )
        # pragma: no mutate end
        return str(found[0]) if found else None

    async def find_system_conversation(
        self, user_id: str, purpose: SystemPurpose
    ) -> ConversationDocument | None:
        """Return the user's one system-generated conversation for a purpose, if it exists."""
        return await self._find_one(
            _Head.user_id == user_id,
            _Head.system_purpose == purpose.value,
        )

    async def recent_for_user(self, user_id: str, *, limit: int) -> list[StoredConversation]:
        """Return the user's most recent conversations, each with its newest page of entries."""
        heads = await self._read_heads(
            _Head.user_id == user_id, _Head.temporary.is_(None), newest_first=True, limit=limit
        )
        return await self._with_pages(heads)

    async def find_todo_conversation_id(self, user_id: str, todo_id: str) -> str | None:
        """Return the id of the chat bound to a tracked todo, or None before its first open or run."""
        found = await self._scalars(
            select(_Head.conversation_id).where(_Head.user_id == user_id, _Head.todo_id == todo_id)
        )
        return str(found[0]) if found else None

    async def get_todo_id(self, conversation_id: str, *, user_id: str) -> str | None:
        """Return the tracked todo this conversation belongs to, or None for any other chat."""
        found = await self._scalars(select(_Head.todo_id).where(*head_is(conversation_id, user_id)))
        return None if not found or found[0] is None else str(found[0])

    @override
    async def create(self, doc: ConversationDocument) -> StoredConversation:
        """Insert the conversation's head at an empty log.

        conversation_id is unique across every user: an id this user already holds raises
        ConversationAlreadyExistsError (a concurrent first send lost the race), one another user
        holds raises ConversationIdTakenError, and a second chat for one tracked todo raises
        AlreadyExistsError.
        """
        now = datetime.now(UTC)
        values = {
            **self._dump(doc),
            _CREATED_AT: doc.createdAt or now,
            _ACTIVITY_AT: doc.updatedAt or now,
            "log_head": 0,
            "artifacts_unseeded": doc.artifacts_unseeded,
        }
        # pragma: no mutate start — RETURNING NULL yields the same rows as RETURNING the id
        inserted = await self._scalars(
            pg_insert(_Head)
            .values(values)
            .on_conflict_do_nothing()
            .returning(_Head.conversation_id)
        )
        # pragma: no mutate end
        if not inserted:
            await self._raise_held(doc)
        created = await self.get(doc.conversation_id, user_id=doc.user_id)
        if created is None:
            raise ConversationAlreadyExistsError(
                message=f"conversation {doc.conversation_id} was deleted as it was created",
                meta={"conversation_id": doc.conversation_id},
            )
        return created

    async def try_create(self, doc: ConversationDocument) -> bool:
        """Insert the conversation; False when a unique key already holds it.

        The partial unique index on (user_id, todo_id) admits one chat per tracked todo, so the
        loser of a creation race learns it here instead of duplicating it.
        """
        try:
            await self.create(doc)
        except (AlreadyExistsError, ConversationAlreadyExistsError):
            return False
        return True

    async def _raise_held(self, doc: ConversationDocument) -> None:
        """Say who already holds doc's conversation id; a held todo binding is AlreadyExistsError."""
        meta: dict[str, object] = {"conversation_id": doc.conversation_id}
        holders = await self._scalars(
            select(_Head.user_id).where(_Head.conversation_id == doc.conversation_id)
        )
        if not holders:
            raise AlreadyExistsError(f"todo {doc.todo_id} already has a conversation")
        if holders[0] != doc.user_id:
            raise ConversationIdTakenError(
                message=f"conversation id {doc.conversation_id} belongs to another user",
                meta=meta,
            )
        raise ConversationAlreadyExistsError(
            message=f"conversation {doc.conversation_id} already exists", meta=meta
        )

    @override
    async def delete(self, doc_id: str, *, user_id: str) -> bool:
        """Delete the conversation; its entries and everything else it owns go with it."""
        return bool(await self._delete_conversations(user_id, _Head.conversation_id == doc_id))

    async def delete_for_todos(self, user_id: str, todo_ids: Sequence[str]) -> list[str]:
        """Delete the chats bound to these todos, returning their ids."""
        return await self._delete_conversations(user_id, _Head.todo_id.in_(list(todo_ids)))

    @unit_of_work
    async def retitle_todo_chats(
        self, user_id: str, todo_ids: Sequence[str], description: str
    ) -> None:
        """Give the chats bound to these todos their todo's new title."""
        uow = current_unit()
        retitled = await self._scalars(
            sql_update(_Head)
            .where(_Head.user_id == user_id, _Head.todo_id.in_(list(todo_ids)))
            .values(description=description, activity_at=func.now())
            .returning(_Head.conversation_id)
        )
        for conversation_id in retitled:
            uow.after_commit(self._row_changed(str(conversation_id), user_id))

    async def find_updated_since(
        self, user_id: str, items: list[ConversationSyncItem]
    ) -> list[StoredConversation]:
        """Batch-fetch conversations changed since each item's last-seen time, with their newest entries.

        A missing or unparseable time includes that conversation unconditionally.
        """
        if not items:
            return []
        heads = await self._read_heads(
            _Head.user_id == user_id, or_(*(_changed_since(item) for item in items))
        )
        return await self._with_pages(heads)

    # ---- search / pinned ----

    async def list_pinned_messages(self, user_id: str) -> list[ConversationMessageHit]:
        """Every pinned message across the user's conversations."""
        pinned = await self._find_entries(
            user_id,
            ENTRIES.pinned,
            ENTRIES.kind.in_(sorted(PINNABLE_KINDS)),
            counted=_Head.temporary.is_(None),
        )
        return await self._hits(user_id, pinned)

    async def search(
        self, user_id: str, *, pattern: str, limit: int = SEARCH_RESULT_LIMIT
    ) -> ConversationSearchResults:
        """Case-insensitive regex search across message text and conversation descriptions, newest first, at most limit of each.

        pattern is treated as a literal: the caller passes an escaped query. A tracked todo's chat
        is reached from its todo, never from search.
        """
        found = await self._find_entries(
            user_id,
            ENTRIES.kind.in_(sorted(TEXT_KINDS)),
            ENTRIES.text.regexp_match(pattern, flags="i"),
            counted=and_(_Head.todo_id.is_(None), _Head.temporary.is_(None)),
            newest_first=True,
            limit=limit,
        )
        described = await self._rows(
            select(_Head.conversation_id, _Head.description)
            .where(
                _Head.user_id == user_id,
                _Head.todo_id.is_(None),
                _Head.temporary.is_(None),
                _Head.description.regexp_match(pattern, flags="i"),
            )
            .order_by(_Head.activity_at.desc().nulls_last(), _Head.conversation_id)
            .limit(limit)
        )
        return ConversationSearchResults(
            messages=await self._hits(user_id, found),
            conversations=[ConversationDescriptionHit.model_validate(row) for row in described],
        )

    # ---- bulk deletes / maintenance ----

    async def delete_all_for_user(self, user_id: str) -> list[str]:
        """Delete every conversation for a user, returning their ids."""
        return await self._delete_conversations(user_id)

    async def delete_all_chats_for_user(self, user_id: str) -> list[str]:
        """Delete the user's chats but each tracked todo's, which goes with its todo, and temporary ones, which end."""
        return await self._delete_conversations(
            user_id, _Head.todo_id.is_(None), _Head.temporary.is_(None)
        )

    async def delete_onboarding_demos(self, user_id: str) -> int:
        """Delete the user's onboarding-demo conversations."""
        return len(await self._delete_conversations(user_id, _Head.is_onboarding_demo.is_(True)))

    async def all_conversation_ids(self) -> list[str]:
        """Every live conversation id across all users, the checkpoint orphan sweep's source of truth (unscoped)."""
        return await self._distinct("conversation_id")

    async def owners_of(self, conversation_ids: Sequence[str]) -> dict[str, str]:
        """Map each existing conversation id to its owner (unscoped: a maintenance read with ids but no user)."""
        rows = await self._rows(
            select(_Head.conversation_id, _Head.user_id).where(
                _Head.conversation_id.in_(list(conversation_ids))
            )
        )
        return {
            str(row[_HEAD_COLUMNS.conversation_id]): str(row[_HEAD_COLUMNS.user_id]) for row in rows
        }

    # ---- the document and the head ----

    @override
    def _document_select(self) -> Select[tuple[object, ...]]:
        return cast(
            "Select[tuple[object, ...]]",
            select(
                *self._document_columns(),
                self._column(_CREATED_AT),
                self._column(_ACTIVITY_AT),
                _Head.awaiting_approval,
            ),
        )

    @override
    def _to_model(self, row: RowMapping) -> ConversationDocument:
        return ConversationDocument.model_validate(
            {
                **{
                    name: row[self._columns[name]]
                    for name in ConversationDocument.model_fields
                    if name not in self.composed_fields
                },
                "createdAt": row[_CREATED_AT],
                "updatedAt": row[_ACTIVITY_AT],
                _AWAITING: row[_AWAITING],
            }
        )

    def _head_select(self) -> Select[tuple[object, ...]]:
        return cast(
            "Select[tuple[object, ...]]",
            self._document_select().add_columns(_Head.log_head, _Head.state),
        )

    def _head_from_row(self, row: RowMapping) -> Head:
        log_head = int(row[_HEAD_COLUMNS.log_head] or 0)
        stored = row[_HEAD_COLUMNS.state]
        state = None if stored is None else ConversationState.model_validate(stored)
        return Head(
            document=self._to_model(row),
            log_head=log_head,
            state=current_state(state, log_head),
        )

    # The unordered default is a sync read, which promises no order; newest_first=True is the pinned one.
    async def _read_heads(
        self,
        *where: ColumnElement[bool],
        newest_first: bool = False,  # pragma: no mutate
        limit: int = 0,
    ) -> list[Head]:
        statement = self._head_select().where(*where)
        if newest_first:
            statement = statement.order_by(_Head.created_at.desc().nulls_last())
        if limit:
            statement = statement.limit(limit)
        return [self._head_from_row(row) for row in await self._rows(statement)]

    def _row_changed(self, conversation_id: str, user_id: str) -> AfterCommit:
        """Return the after-commit effect telling the user's clients a conversation's list row changed."""

        async def announce() -> None:
            spawn_logged_task(
                "conversation_list_push",
                websocket_manager.announce(
                    user_id,
                    {"type": CONVERSATION_LIST_CHANGED_EVENT, "conversation_id": conversation_id},
                ),
                conversation_id=conversation_id,
            )

        return announce

    @unit_of_work
    async def _set_fields(
        self,
        conversation_id: str,
        user_id: str,
        fields: dict[str, object],
        *only_if: ColumnElement[bool],
    ) -> bool:
        uow = current_unit()
        # pragma: no mutate start — RETURNING NULL yields the same rows as RETURNING the id
        changed = await self._scalars(
            sql_update(_Head)
            .where(*head_is(conversation_id, user_id), *only_if)
            .values(**fields, activity_at=func.now())
            .returning(_Head.conversation_id)
        )
        # pragma: no mutate end
        if changed:
            uow.after_commit(self._row_changed(conversation_id, user_id))
        return bool(changed)

    async def _summaries(
        self, *where: ColumnElement[bool], skip: int = 0, limit: int = 0
    ) -> list[ConversationSummary]:
        statement = (
            select(
                _Head.conversation_id,
                _Head.user_id,
                _Head.description,
                _Head.starred,
                _Head.system_purpose,
                _Head.is_unread,
                _Head.source,
                _Head.awaiting_approval,
                _Head.created_at,
                _Head.activity_at,
            )
            .where(*where)
            .order_by(_Head.created_at.desc().nulls_last())
        )
        if skip:
            statement = statement.offset(skip)
        if limit:
            statement = statement.limit(limit)
        return [
            ConversationSummary.model_validate(
                {
                    **{key: value for key, value in row.items() if key not in _TIMES},
                    "createdAt": row[_CREATED_AT],
                    "updatedAt": row[_ACTIVITY_AT],
                }
            )
            for row in await self._rows(statement)
        ]

    def _listed(self) -> tuple[ColumnElement[bool], ...]:
        # Bot conversations live on their platform, a tracked todo's chat on its todo, a temporary one nowhere.
        return (
            _Head.source.not_in(_BOT_SOURCE_VALUES),
            _Head.todo_id.is_(None),
            _Head.temporary.is_(None),
        )

    def _active(self, user_id: str) -> tuple[ColumnElement[bool], ...]:
        return (
            _Head.user_id == user_id,
            _Head.starred.is_not(True),
            self._in_sidebar(),
            *self._listed(),
        )

    def _in_sidebar(self) -> ColumnElement[bool]:
        # Background runs stay out of the sidebar unless their work awaits the user's approval.
        return or_(_Head.source != ConversationSource.BACKGROUND.value, _Head.awaiting_approval)

    @unit_of_work
    async def _delete_conversations(self, user_id: str, *where: ColumnElement[bool]) -> list[str]:
        """Delete the user's conversations matching where, returning their ids.

        Their rows cascade, and those hold the only record of their files, so the outbox is owed
        the files in the same transaction.
        """
        # Locked first: no file can join a conversation once its files were read.
        locked = await self._scalars(
            select(_Head.conversation_id).where(_Head.user_id == user_id, *where).with_for_update()
        )
        doomed = [str(conversation_id) for conversation_id in locked]
        if not doomed:
            return []
        urls = {
            *await file_repository.urls_in_conversations(user_id, doomed),
            *await self.image_urls_for_user(user_id, doomed),
            *await self.step_screenshot_urls(user_id, doomed),
            *await browser_task_repository.screenshot_urls(user_id, doomed),
        }
        await outbox_repository.add(_leftovers_owed(user_id, doomed, urls), user_id=user_id)
        await self._rowcount(delete(_Head).where(_Head.conversation_id.in_(doomed)))
        return doomed

    # ---- the entry log's reads ----

    async def _entries(self, head: Head, window: EntryWindow) -> list[LoggedEntry]:
        """Read head's entries in window, in seq order (newest first when the window says so)."""
        statement = select(*ENTRY_COLUMNS).where(
            *entries_of(head.conversation_id, head.user_id), *window.clauses(head.log_head)
        )
        descending = bool(window.limit) or window.newest_first
        statement = statement.order_by(ENTRIES.seq.desc() if descending else ENTRIES.seq)
        if window.limit:
            statement = statement.limit(window.limit)
        logged = [logged_from_row(row) for row in await self._rows(statement)]
        if descending and not window.newest_first:
            logged.reverse()
        return logged

    async def _page(self, head: Head, *, before_seq: int | None, limit: int) -> LogPage:
        """Read the newest limit entries before before_seq, reaching back to every opener they complete."""
        page = await self._with_openers(
            head, await self._entries(head, EntryWindow(before_seq=before_seq, limit=limit))
        )
        # pragma: no mutate start — only existence is read: the limit bounds the read, never the answer
        older = bool(page) and bool(
            await self._entries(head, EntryWindow(before_seq=page[0].seq, limit=1))
        )
        # pragma: no mutate end
        return LogPage(
            entries=[
                EntryFrame(seq=logged.seq, at=logged.at, entry=logged.entry) for logged in page
            ],
            state=state_frame(head.state),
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
            # pragma: no mutate start — missing openers precede the page and are opener kinds: both filters only bound the read
            named = EntryWindow(before_seq=page[0].seq, named=missing, kinds=OPENER_KINDS)
            # pragma: no mutate end
            openers = await self._entries(head, named)
            if not openers:
                return page
            span = EntryWindow(after_seq=openers[0].seq - 1, before_seq=page[0].seq)
            page = [*await self._entries(head, span), *page]
        return page

    async def _with_pages(self, heads: Sequence[Head]) -> list[StoredConversation]:
        """Read each head's newest page, only SYNC_PAGE_READ_CONCURRENCY at a time."""
        slots = asyncio.Semaphore(SYNC_PAGE_READ_CONCURRENCY)

        async def read_page(head: Head) -> StoredConversation:
            async with slots:
                return await self._with_page(head)

        return list(await asyncio.gather(*(read_page(head) for head in heads)))

    async def _with_page(self, head: Head) -> StoredConversation:
        page = await self._page(head, before_seq=None, limit=CONVERSATION_READ_LIMIT)
        return StoredConversation.model_validate({**dict(head.document), **dict(page)})

    async def _hits(self, user_id: str, rows: Sequence[StoredRow]) -> list[ConversationMessageHit]:
        """Project cross-conversation rows one message apiece, with their settles and quotes."""

        async def lookup(ids: Sequence[str], reply_ids: Sequence[str]) -> list[StoredRow]:
            return await self._find_entries(
                user_id,
                ENTRIES.kind.in_(sorted(RELATED_KINDS)),
                or_(ENTRIES.entry_id.in_(list(ids)), ENTRIES.reply_id.in_(list(reply_ids))),
            )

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

    async def _find_entries(
        self,
        user_id: str,
        *where: ColumnElement[bool],
        counted: ColumnElement[bool] | None = None,
        newest_first: bool = False,
        limit: int = 0,
    ) -> list[StoredRow]:
        """Log entries matching where across the user's conversations, by commit time.

        counted names the heads whose entries count (every head by default).
        """
        statement = select(ENTRIES.conversation_id, *ENTRY_COLUMNS).where(
            ENTRIES.user_id == user_id, *where
        )
        if counted is not None:
            # pragma: no mutate start — the entries' foreign key to the head is the only join SQLAlchemy can infer
            statement = statement.join(
                _Head, _Head.conversation_id == ENTRIES.conversation_id
            ).where(counted)
            # pragma: no mutate end
        order = (ENTRIES.at, ENTRIES.seq)
        statement = statement.order_by(
            *(column.desc() for column in order) if newest_first else order
        )
        if limit:
            statement = statement.limit(limit)
        return [
            StoredRow(
                conversation_id=str(row[ENTRIES.conversation_id]), logged=logged_from_row(row)
            )
            for row in await self._rows(statement)
        ]


conversation_repository = ConversationRepository()


def _changed_since(item: ConversationSyncItem) -> ColumnElement[bool]:
    """Match item's conversation when it changed after the time the client last saw, or always without one."""
    cutoff = item.last_updated
    changed = (
        true() if cutoff is None else or_(_Head.activity_at > cutoff, _Head.activity_at.is_(None))
    )
    return and_(_Head.conversation_id == item.conversation_id, changed)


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
