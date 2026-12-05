"""Persistence-side models for the ``conversations`` collection, plus the
conversation endpoints' response shapes.

The persistence models describe the document as it is actually stored and read
back — distinct from the API *request* models, which live in ``chat_models``.
A conversation's messages are its log's entries (conversation_log_models); the
old embedded message shape is known only to the entries migration.

The response models at the bottom of this file live here rather than alongside
the requests in ``chat_models`` because they are built from the persistence
shapes above (``ConversationSummary``, ``ConversationMessageHit``) — and
``conversation_models`` already imports ``chat_models``, so the other direction
would be a cycle.

Timestamps are the legacy camelCase pair: ``createdAt`` is an ISO string written
at insert time, ``updatedAt`` is a BSON date bumped via ``$currentDate`` on every
write. They are intentionally NOT the base's stamped snake_case ``created_at`` /
``updated_at`` — normalizing them to the standard pair is a tracked follow-up, so
the repository bumps ``updatedAt`` explicitly on each write rather than relying on
the base's auto-stamp.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.constants.chat import BOT_CONVERSATION_SOURCES
from app.models.artifact_models import ArtifactRegistryEntry
from app.models.chat_models import ConversationModel, ConversationSource, SystemPurpose
from app.models.conversation_frame_models import EntryFrame, StateFrame
from app.models.conversation_screen_models import ScreenItem, TextItem
from app.models.document_models import UserScopedDocument
from app.schemas.common import ResponseModel
from app.utils.artifact_utils import FILE_LINKS


class ConversationDocument(UserScopedDocument, ConversationModel):
    """A conversation head as the repository returns it: the create request's fields and what the server keeps.

    Undeclared stored fields (the old embedded messages, the migration's marks) never reach a client.
    """

    model_config = ConfigDict(extra="ignore")

    starred: bool | None = None
    # Derived on read from the log's state (never stored): live work awaits the user's approval.
    awaiting_approval: bool = Field(default=False, exclude=True)
    # The tracked todo whose chat this is: its runs execute here. Such a chat is
    # reached only from its todo, never listed (see _listed). Set once at creation.
    todo_id: str | None = None
    # Conversation-level artifact registry: one entry per agent-written file, deduped by path.
    artifacts: list[ArtifactRegistryEntry] = Field(default_factory=list)
    # A recreated doc whose registry could not be read from disk yet: the next finished
    # work records the files on disk instead of carding them. Never reaches a client.
    artifacts_unseeded: bool = Field(default=False, exclude=True)
    createdAt: str | None = None
    updatedAt: datetime | None = None

    @property
    def listed(self) -> bool:
        """Whether the conversation list shows it: a bot chat lives on its platform, a todo's chat on its todo."""
        return self.todo_id is None and self.source not in BOT_CONVERSATION_SOURCES


class ConversationUpdate(BaseModel):
    """Typed ``$set`` fields for a conversation. The repository bumps ``updatedAt``
    itself, so it is not part of the update surface."""

    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    starred: bool | None = None
    is_unread: bool | None = None


class ConversationSummary(ResponseModel):
    """The projected conversation-list row — every field the web list consumes,
    without the heavy ``messages`` array."""

    model_config = ConfigDict(extra="allow")

    conversation_id: str
    user_id: str
    description: str | None = None
    starred: bool | None = None
    is_system_generated: bool | None = None
    system_purpose: SystemPurpose | None = None
    is_unread: bool | None = None
    source: ConversationSource | None = None
    # Live work in the conversation awaits the user's approval: the sidebar's dot.
    awaiting_approval: bool = False
    createdAt: str | None = None
    updatedAt: datetime | None = None

    @computed_field
    def url(self) -> str:
        """Return the conversation's web app page, built here so no client spells the route itself."""
        return FILE_LINKS.conversation_page(self.conversation_id)


class ConversationMessageHit(BaseModel):
    """A message's screen item, as the conversation's screen shows it, tagged with its conversation id."""

    conversation_id: str
    item: TextItem


class ConversationDescriptionHit(BaseModel):
    """A conversation matched by its description in a text search."""

    conversation_id: str
    description: str | None = None


class ConversationSearchResults(BaseModel):
    """The two facets of a conversation text search (``$facet`` output)."""

    messages: list[ConversationMessageHit] = Field(default_factory=list)
    conversations: list[ConversationDescriptionHit] = Field(default_factory=list)


class BotReplyRow(BaseModel):
    """One unwound bot-platform user message — the briefing engine's reply-sync
    read (``ConversationRepository.list_bot_replies_since``)."""

    model_config = ConfigDict(extra="ignore")

    source: str | None = None
    text: str | None = None


# ---------------------------------------------------------------------------
# Conversation endpoint responses
# ---------------------------------------------------------------------------


class CreateConversationResponse(BaseModel):
    """Acknowledgement for a newly created conversation."""

    conversation_id: str
    user_id: str
    createdAt: str
    detail: str


class SystemConversationCreated(BaseModel):
    """A system-generated conversation (workflow / email / reminder processing).

    Carries more than :class:`CreateConversationResponse` because the caller that
    binds the conversation to its workflow reads the system flags back. Not an
    endpoint response — no route creates a system conversation.
    """

    conversation_id: str
    user_id: str
    description: str
    is_system_generated: bool
    system_purpose: SystemPurpose
    createdAt: str
    detail: str


class ConversationListResponse(ResponseModel):
    """One page of the conversation list: every starred conversation followed by
    the requested page of the non-starred ones."""

    conversations: list[ConversationSummary]
    total: int
    page: int
    limit: int
    total_pages: int


class LogPage(BaseModel):
    """A run of the log's entries, oldest first, as the repository reads it.

    A page never starts inside an open span: it reaches back to the Reply, WorkStarted or
    ApprovalRequested of every settle, finish, join or decision it holds. state is the head's;
    cursor is the seq an older page is read before, set exactly when has_older.
    """

    entries: list[EntryFrame] = Field(default_factory=list)
    state: StateFrame
    has_older: bool = False
    cursor: int | None = None


class StoredConversation(ConversationDocument, LogPage):
    """A conversation as the repository reads it: its head's fields and the newest page of its log."""


class ConversationEntriesPage(ResponseModel):
    """A page of the conversation's screen, oldest first: the items its log page projects to.

    state is the head's, so a page alone shows the loading row, live work and approvals;
    cursor is the seq an older page is read before, set exactly when has_older.
    """

    items: list[ScreenItem] = Field(default_factory=list)
    state: StateFrame
    has_older: bool = False
    cursor: int | None = None


class LoadedConversation(ConversationDocument, ConversationEntriesPage):
    """A conversation as a load returns it: its head's fields and the newest page of its screen."""


class ConversationSyncRow(ConversationEntriesPage):
    """One batch-sync row: the conversation's client-visible fields, its newest page of items and its artifacts."""

    conversation_id: str
    description: str
    starred: bool | None = None
    is_system_generated: bool | None = None
    system_purpose: SystemPurpose | None = None
    is_unread: bool | None = None
    createdAt: str | None = None
    updatedAt: datetime | None = None
    # Mirrored verbatim from the document (see ConversationDocument.artifacts).
    artifacts: list[ArtifactRegistryEntry] = Field(default_factory=list)
    # Live work in the conversation awaits the user's approval: the sidebar's dot.
    awaiting_approval: bool = False
    todo_id: str | None = None
    source: ConversationSource | None = None
    # False for a chat the conversation list never shows (a todo's, a bot's): absent there is not deleted.
    listed: bool


class BatchSyncResponse(ResponseModel):
    """The conversations a client's sync request found stale."""

    conversations: list[ConversationSyncRow] = Field(default_factory=list)
    # Requested ids the user has no conversation for: a client drops them, as it
    # cannot learn of a deleted chat that is never listed (a tracked todo's).
    missing: list[str] = Field(default_factory=list)


class ConversationActionResponse(BaseModel):
    """Acknowledgement for a conversation-scoped action that reports back which
    conversation it applied to — delete, rename, mark read/unread."""

    message: str
    conversation_id: str


class DeleteAllConversationsResponse(BaseModel):
    """Acknowledgement for the bulk delete, which names no single conversation."""

    message: str


class StarConversationResponse(BaseModel):
    """Acknowledgement echoing the conversation's new starred state."""

    message: str
    starred: bool


class UpdateDescriptionResponse(ConversationActionResponse):
    """Rename acknowledgement, echoing the description that was stored."""

    description: str


class PinMessageResponse(BaseModel):
    """Acknowledgement echoing a message's new pinned state."""

    message: str
    pinned: bool


class PinnedMessagesResponse(ResponseModel):
    """Every pinned message across the user's conversations."""

    results: list[ConversationMessageHit] = Field(default_factory=list)
