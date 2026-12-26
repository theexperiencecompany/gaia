"""Conversations: heads, their entry log, chat-platform sessions, and approvals."""

from datetime import datetime
from typing import get_args

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ColumnElement,
    Computed,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    and_,
    column,
    literal_column,
    or_,
    text as sql_text,
)
from sqlalchemy.orm import Mapped

from app.constants.chat import ConversationSource
from app.constants.hil import CONNECTED_APP_OWNER, BackgroundOwner
from app.constants.platform_links import Platform
from app.constants.tasks import MailTrouble
from app.db.postgresql import Base
from app.db.tables.column_kinds import IdIssuer, Process, external_id, own_handle, process_id
from app.db.tables.columns import (
    CONVERSATION_ID,
    AwareDateTime,
    OnDelete,
    array_of,
    created_at_column,
    jsonb,
    mapped_column,
    members,
    not_blank,
    object_id,
    one_of,
    owned_reference,
    owner_key,
    updated_at_column,
    user_id_column,
)
from app.models.chat_models import SystemPurpose
from app.models.conversation_log_models import EntryKind
from shared.py.approvals import ActionResult, ApprovalOutcome

#: A head the sweep must visit: inputs no reply answered, or live work. The sweep index's predicate,
#: so the sweep's query states it word for word.
SWEEP_DUE: ColumnElement[bool] = or_(column("has_unsettled_waking"), column("has_work"))
#: An entry still holding tool cards the retention sweep has not cut: its index's predicate.
OUTPUTS_TO_DROP = "NOT outputs_dropped AND jsonb_array_length(tool_data) > 0"
#: An approval that still holds its call: undecided, or approved and not yet started. The live
#: unique index's predicate, and the ON CONFLICT target that infers it, so both are this one expression.
APPROVAL_LIVE: ColumnElement[bool] = or_(
    column("outcome").is_(None),
    and_(
        column("outcome") == literal_column(f"'{ApprovalOutcome.APPROVED.value}'"),
        column("action").is_(None),
    ),
)


class ConversationRow(Base):
    """A conversation's head: who owns it, how it shows in the list, and the log's runtime state."""

    __tablename__ = "conversations"

    conversation_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="New Chat")
    source: Mapped[str] = mapped_column(Text, nullable=False)
    system_purpose: Mapped[str | None] = mapped_column(Text)
    is_unread: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_onboarding_demo: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    starred: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    task_id: Mapped[str | None] = mapped_column(
        Text, comment="The task whose runs happen here; a task has one such chat"
    )
    connected_app_grant_id: Mapped[str | None] = mapped_column(
        Text, comment="The connected app's grant whose ask opened the conversation; set once"
    )
    artifacts: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="The conversation's artifact registry (ArtifactRegistryEntry list), replaced whole",
    )
    artifacts_unseeded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    created_at: Mapped[datetime] = created_at_column()
    activity_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="Last conversation activity (Mongo updatedAt); unlike updated_at, not every write",
    )
    log_head: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment=(
            "The log runtime's ConversationState, replaced whole under compare-and-set on"
            " log_head and comms; SQL reads it through the generated columns below"
        ),
    )
    comms: Mapped[str | None] = mapped_column(Text, Computed("state ->> 'comms'", persisted=True))
    has_unsettled_waking: Mapped[bool] = mapped_column(
        Boolean,
        Computed(
            "coalesce(jsonb_array_length(state -> 'unsettled_waking') > 0, false)", persisted=True
        ),
        nullable=False,
    )
    has_work: Mapped[bool] = mapped_column(
        Boolean,
        Computed("coalesce(jsonb_array_length(state -> 'work') > 0, false)", persisted=True),
        nullable=False,
    )
    awaiting_approval: Mapped[bool] = mapped_column(
        Boolean,
        Computed(
            "coalesce(jsonb_path_exists(state, '$.work[*].pending_approvals[0]'::jsonpath), false)",
            persisted=True,
        ),
        nullable=False,
    )
    runner_epoch: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    runner_held_epoch: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("task_id", "tasks", OnDelete.SET_NULL, use_alter=True),
        owned_reference(
            "connected_app_grant_id", "connected_app_grants", OnDelete.CASCADE, use_alter=True
        ),
        one_of("source", members(ConversationSource)),
        one_of("system_purpose", members(SystemPurpose)),
        PrimaryKeyConstraint("conversation_id"),
        # The target of the entries' (conversation_id, user_id) key: an entry's owner is its conversation's.
        UniqueConstraint("conversation_id", "user_id"),
        Index("ix_conversations_user_id_created_at", "user_id", sql_text("created_at DESC")),
        Index(
            "ix_conversations_user_id_starred_created_at",
            "user_id",
            "starred",
            sql_text("created_at DESC"),
        ),
        Index(
            "uq_conversations_task_id",
            "task_id",
            "user_id",
            unique=True,
            postgresql_where=sql_text("task_id IS NOT NULL"),
        ),
        Index(
            "ix_conversations_connected_app_grant_id_user_id", "connected_app_grant_id", "user_id"
        ),
        Index("ix_conversations_sweep_due", "conversation_id", postgresql_where=SWEEP_DUE),
    )


class ConversationEntryRow(Base):
    """One committed entry of a conversation's log: its keys, what it is, and its message fields."""

    __tablename__ = "conversation_entries"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    conversation_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_id: Mapped[str] = mapped_column(Text, nullable=False, **own_handle())
    at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    revision: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str | None] = mapped_column(Text)
    reply_id: Mapped[str | None] = mapped_column(Text, **own_handle())
    task_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.WORK_ITEM))
    # No foreign key: the log is history, and names an approval the ledger may since have dropped.
    approval_id: Mapped[str | None] = mapped_column(Text, **own_handle())
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    tool_data: Mapped[list[dict[str, object]] | None] = mapped_column(
        jsonb(),
        comment="The entry's tool cards; the retention sweep rewrites them apart from the body",
    )
    outputs_dropped: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    body: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="{}",
        comment="The entry's remaining message fields, shaped by its kind, read and written whole",
    )
    surface: Mapped[str | None] = mapped_column(
        Text, Computed("body ->> 'surface'", persisted=True)
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        not_blank("text"),
        object_id(),
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.conversation_id", "conversations.user_id"],
            ondelete="CASCADE",
        ),
        one_of("kind", members(EntryKind)),
        UniqueConstraint("conversation_id", "user_id", "seq"),
        UniqueConstraint("conversation_id", "entry_id"),
        Index("ix_conversation_entries_user_id_entry_id", "user_id", "entry_id"),
        Index(
            "ix_conversation_entries_user_id_reply_id",
            "user_id",
            "reply_id",
            postgresql_where=sql_text("reply_id IS NOT NULL"),
        ),
        Index("ix_conversation_entries_user_id_kind_at", "user_id", "kind", "at"),
        Index(
            "ix_conversation_entries_user_id_at_pinned",
            "user_id",
            "at",
            postgresql_where=sql_text("pinned"),
        ),
        Index(
            "ix_conversation_entries_at_outputs_to_drop",
            "at",
            postgresql_where=sql_text(OUTPUTS_TO_DROP),
        ),
    )


class BotSessionRow(Base):
    """A chat platform thread bound to a conversation, and what of it the bot still owes the user."""

    __tablename__ = "bot_sessions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_key: Mapped[str] = mapped_column(Text, nullable=False)
    conversation_id: Mapped[str] = mapped_column(
        Text, ForeignKey(CONVERSATION_ID, ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(Text, nullable=False)
    platform_user_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.CHAT_PLATFORM)
    )
    channel_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.CHAT_PLATFORM))
    created_at: Mapped[datetime] = created_at_column()
    delivered_seq: Mapped[int | None] = mapped_column(Integer)
    owed_seq: Mapped[int | None] = mapped_column(Integer)
    partial_reply_id: Mapped[str | None] = mapped_column(
        Text, **process_id(Process.STREAMING_REPLY)
    )
    partial_reply_bubbles: Mapped[int | None] = mapped_column(Integer)
    partial_reply_open_message_ids: Mapped[list[str] | None] = mapped_column(array_of(Text))
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("platform", members(Platform)),
        object_id(),
        CheckConstraint("(delivered_seq IS NULL) = (owed_seq IS NULL)", name="delivery_whole"),
        CheckConstraint(
            "(partial_reply_id IS NULL) = (partial_reply_bubbles IS NULL)"
            " AND (partial_reply_id IS NULL) = (partial_reply_open_message_ids IS NULL)"
            " AND (partial_reply_id IS NULL OR delivered_seq IS NOT NULL)",
            name="partial_reply_whole",
        ),
        UniqueConstraint("session_key"),
        Index("ix_bot_sessions_conversation_id", "conversation_id"),
        Index("ix_bot_sessions_platform_platform_user_id", "platform", "platform_user_id"),
        Index("ix_bot_sessions_updated_at", "updated_at"),
    )


class BotSessionOwedReactionRow(Base):
    """A reaction the bot owes a platform message, kept until delivered or too old."""

    __tablename__ = "bot_session_owed_reactions"

    session_id: Mapped[str] = mapped_column(
        Text, ForeignKey("bot_sessions.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str] = mapped_column(Text, nullable=False)
    emoji: Mapped[str] = mapped_column(Text, nullable=False)
    owed_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("session_id", "message_id", "emoji"),
        Index("ix_bot_session_owed_reactions_owed_at", "owed_at"),
    )


class ApprovalLedgerRow(Base):
    """One proposed gated action, its user's decision and how carrying it out went."""

    __tablename__ = "approval_ledger"

    approval_id: Mapped[str] = mapped_column(Text, nullable=False)
    conversation_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    tool_key: Mapped[str | None] = mapped_column(Text)
    args: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="{}",
        comment="The gated tool call's arguments as proposed, read and executed whole",
    )
    account: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    preview: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    #: The integration the call acts in, as the user would say it; naming it answers the ask.
    about: Mapped[str | None] = mapped_column(Text)
    owner_agent: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    owner_run_type: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.AGENT_RUN))
    answered: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="The question the background run had asked and what the user typed to it; the run it"
        " resumes goes on with it",
    )
    proposing_run_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.AGENT_RUN))
    approved_draft_digest: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.WORK_ITEM))
    delivering_since: Mapped[datetime | None] = mapped_column(AwareDateTime())
    outcome: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str | None] = mapped_column(Text)
    feedback: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    v: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = created_at_column()
    executing_started_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    #: The bot chat a background work's approval was sent to, where a reply decides it.
    reply_to: Mapped[str | None] = mapped_column(Text)
    answer_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="The user answered it on its task: the answer counts from then unless taken back",
    )
    sent_thread_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.INTEGRATION))
    undelivered_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="When a mail it was to send is known to have reached nobody"
    )
    undelivered_why: Mapped[str | None] = mapped_column(
        Text, comment="Why that mail reached nobody; NULL when nobody knows"
    )
    undelivered_settled_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(),
        comment="The user left that mail out or said what to do instead, or a later one took its place",
    )
    replaces_id: Mapped[str | None] = mapped_column(
        Text, comment="The approval whose mail reached nobody, which this one sends again"
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference(
            "conversation_id", "conversations", OnDelete.CASCADE, parent_key="conversation_id"
        ),
        owned_reference(
            "replaces_id", "approval_ledger", OnDelete.SET_NULL, parent_key="approval_id"
        ),
        PrimaryKeyConstraint("approval_id"),
        owner_key("approval_id"),
        one_of("undelivered_why", members(MailTrouble)),
        CheckConstraint(
            "undelivered_at IS NOT NULL"
            " OR (undelivered_why IS NULL AND undelivered_settled_at IS NULL)",
            name="undelivered_whole",
        ),
        CheckConstraint("replaces_id <> approval_id", name="replaces_another"),
        # Naming approval_id in the check above takes the automatic one away from it.
        not_blank("approval_id"),
        # A mail that comes back finds what sent it by the thread it went out on.
        Index(
            "ix_approval_ledger_user_id_sent_thread_id",
            "user_id",
            "sent_thread_id",
            postgresql_where=sql_text("sent_thread_id IS NOT NULL"),
        ),
        Index(
            "ix_approval_ledger_user_id_undelivered",
            "user_id",
            "conversation_id",
            postgresql_where=sql_text(
                "undelivered_at IS NOT NULL AND undelivered_settled_at IS NULL"
            ),
        ),
        Index(
            "ix_approval_ledger_replaces_id_user_id",
            "replaces_id",
            "user_id",
            postgresql_where=sql_text("replaces_id IS NOT NULL"),
        ),
        one_of("outcome", members(ApprovalOutcome)),
        one_of("action", members(ActionResult)),
        one_of("owner_run_type", (*get_args(BackgroundOwner), CONNECTED_APP_OWNER)),
        CheckConstraint("(owner_run_type IS NULL) = (owner_id IS NULL)", name="owner_whole"),
        # Dedup atomicity: the loser of a concurrent propose reads the winner's live row.
        Index(
            "ix_approval_ledger_live_conversation_id_fingerprint",
            "conversation_id",
            "fingerprint",
            unique=True,
            postgresql_where=APPROVAL_LIVE,
        ),
        Index("ix_approval_ledger_conversation_id_outcome", "conversation_id", "outcome"),
        # find_latest_ended: a call's newest ended ask in a chat, the refusal an identical call hears.
        Index(
            "ix_approval_ledger_conversation_id_fingerprint_created_at",
            "conversation_id",
            "fingerprint",
            "created_at",
        ),
        # find_waiting_from_run: a run's approvals still waiting on the user.
        Index(
            "ix_approval_ledger_conversation_id_proposing_run_id_undecided",
            "conversation_id",
            "proposing_run_id",
            postgresql_where=sql_text("outcome IS NULL"),
        ),
        Index(
            "ix_approval_ledger_owner_run_type_owner_id_created_at",
            "owner_run_type",
            "owner_id",
            "created_at",
            postgresql_where=sql_text("owner_run_type IS NOT NULL"),
        ),
        Index("ix_approval_ledger_action_executing_started_at", "action", "executing_started_at"),
        Index(
            "ix_approval_ledger_delivering_since",
            "delivering_since",
            postgresql_where=sql_text("delivering_since IS NOT NULL"),
        ),
        Index("ix_approval_ledger_user_id_outcome_created_at", "user_id", "outcome", "created_at"),
        Index(
            "ix_approval_ledger_user_id_reply_to",
            "user_id",
            "reply_to",
            postgresql_where=sql_text("reply_to IS NOT NULL AND outcome IS NULL"),
        ),
        Index(
            "ix_approval_ledger_pending_tool_name_created_at",
            "tool_name",
            "created_at",
            postgresql_where=sql_text("outcome IS NULL"),
        ),
    )
