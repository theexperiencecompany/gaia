"""Todos with their subtasks and trigger watches, projects, notes, reminders and calendar picks."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.constants.todos import NoReplyPlan, TodoCompleter, WaitingOn
from app.constants.workflows import WorkflowDelivery
from app.db.postgresql import Base
from app.db.tables.columns import (
    members,
    object_id,
    one_of,
    updated_at_column,
    user_id_column,
)
from app.models.reminder_models import AgentType
from app.models.scheduler_models import DeactivationReason, ScheduledTaskStatus
from app.models.todo_models import ExternalRefSource, Priority
from app.models.trigger_subscription_models import (
    ConditionMatch,
    SubscriptionAction,
    SubscriptionResolution,
    TriggerSubscriptionStatus,
)

#: An open todo: the scope of the one-open-todo-per-outside-object rule.
_OPEN_EXTERNAL_REF = "external_ref_id IS NOT NULL AND completed = false"


class ProjectRow(Base):
    """A user's todo project; the default one is the Inbox."""

    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    color: Mapped[str | None] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        Index("ix_projects_user_id_created_at", "user_id", text("created_at DESC")),
        Index("ix_projects_user_id_is_default", "user_id", "is_default"),
        Index("ix_projects_user_id_name", "user_id", "name"),
    )


class TodoRow(Base):
    """A todo; tracked todos also carry their schedule, open state and note bodies."""

    __tablename__ = "todos"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    labels: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_date_timezone: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(Text, nullable=False, server_default="none")
    project_id: Mapped[str | None] = mapped_column(Text, ForeignKey("projects.id"))
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    workflow_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("workflows.id", ondelete="SET NULL")
    )
    workflow_activated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    vfs_path: Mapped[str | None] = mapped_column(Text)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recurrence: Mapped[str | None] = mapped_column(Text)
    gaia_retry_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    references: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    parent_todo_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("todos.id", ondelete="CASCADE")
    )
    delivery: Mapped[str] = mapped_column(Text, nullable=False, server_default="now")
    pause_reason: Mapped[str | None] = mapped_column(Text)
    waiting_on: Mapped[str | None] = mapped_column(Text)
    question: Mapped[str | None] = mapped_column(Text)
    if_no_reply: Mapped[str | None] = mapped_column(Text)
    default_action: Mapped[str | None] = mapped_column(Text)
    reasks_used: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    hold_checks: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[str | None] = mapped_column(Text)
    canvas_content: Mapped[str | None] = mapped_column(Text)
    activity_content: Mapped[str | None] = mapped_column(Text)
    observations_content: Mapped[str | None] = mapped_column(Text)
    log_content: Mapped[str | None] = mapped_column(Text)
    inbox_desk_processed_at: Mapped[dict[str, object] | None] = mapped_column(
        JSONB,
        comment="Inbox desk: each Gmail account's last processed Unix second, raised per key",
    )
    inbox_desk_asked: Mapped[dict[str, object] | None] = mapped_column(
        JSONB,
        comment="Inbox desk: the ISO day each one-time question was first asked, kept per key",
    )
    # References conversations once they live in Postgres; the conversation port adds the key.
    source_conversation_id: Mapped[str | None] = mapped_column(Text)
    external_ref_source: Mapped[str | None] = mapped_column(Text)
    external_ref_id: Mapped[str | None] = mapped_column(Text)
    external_ref_account: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at_column()
    activity_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        comment="When the user or GAIA last acted on the todo; a note repair leaves it",
    )
    search_tsv: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('english', title || ' ' || coalesce(description, ''))", persisted=True
        ),
    )

    __table_args__ = (
        object_id(),
        one_of("priority", members(Priority)),
        one_of("delivery", members(WorkflowDelivery)),
        one_of("pause_reason", members(DeactivationReason)),
        one_of("waiting_on", members(WaitingOn)),
        one_of("if_no_reply", members(NoReplyPlan)),
        one_of("completed_by", members(TodoCompleter)),
        one_of("external_ref_source", members(ExternalRefSource)),
        CheckConstraint(
            "(external_ref_source IS NULL) = (external_ref_id IS NULL)"
            " AND (external_ref_account IS NULL OR external_ref_id IS NOT NULL)",
            name="external_ref_whole",
        ),
        CheckConstraint("external_ref_id <> ''", name="external_ref_id_not_empty"),
        CheckConstraint(
            "(inbox_desk_processed_at IS NULL) = (inbox_desk_asked IS NULL)",
            name="inbox_desk_whole",
        ),
        Index("ix_todos_user_id_created_at", "user_id", text("created_at DESC")),
        Index("ix_todos_user_id_due_date", "user_id", "due_date"),
        Index(
            "ix_todos_user_id_due_date_created_at",
            "user_id",
            "due_date",
            text("created_at DESC"),
            postgresql_where=text("due_date IS NOT NULL"),
        ),
        Index(
            "ix_todos_user_id_completed_created_at", "user_id", "completed", text("created_at DESC")
        ),
        Index("ix_todos_user_id_completed_due_date", "user_id", "completed", "due_date"),
        Index("ix_todos_user_id_completed_completed_at", "user_id", "completed", "completed_at"),
        Index(
            "ix_todos_user_id_priority_created_at", "user_id", "priority", text("created_at DESC")
        ),
        Index("ix_todos_project_id_completed", "project_id", "completed"),
        Index("ix_todos_project_id_due_date", "project_id", "due_date"),
        Index("ix_todos_labels", "labels", postgresql_using="gin"),
        Index(
            "ix_todos_scheduled_at_gaia_retry_count",
            "scheduled_at",
            "gaia_retry_count",
            postgresql_where=text("completed = false AND pause_reason IS NULL"),
        ),
        Index("ix_todos_search_tsv", "search_tsv", postgresql_using="gin"),
        Index(
            "ix_todos_workflow_id",
            "workflow_id",
            postgresql_where=text("workflow_id IS NOT NULL"),
        ),
        Index(
            "ix_todos_parent_todo_id_completed",
            "parent_todo_id",
            "completed",
            postgresql_where=text("parent_todo_id IS NOT NULL"),
        ),
        Index(
            "ix_todos_source_conversation_id",
            "source_conversation_id",
            postgresql_where=text("source_conversation_id IS NOT NULL"),
        ),
        Index(
            "ix_todos_user_id_external_ref_open",
            "user_id",
            "external_ref_source",
            "external_ref_id",
            unique=True,
            postgresql_where=text(_OPEN_EXTERNAL_REF),
        ),
        Index(
            "ix_todos_user_id_external_ref_source_created_at",
            "user_id",
            "external_ref_source",
            "created_at",
            postgresql_where=text("external_ref_source IS NOT NULL"),
        ),
        Index(
            "ix_todos_user_id_external_ref_source_completed_at",
            "user_id",
            "external_ref_source",
            "completed_at",
            postgresql_where=text("external_ref_source IS NOT NULL"),
        ),
    )


class TodoSubtaskRow(Base):
    """One checklist item of a todo, in the todo's order."""

    __tablename__ = "todo_subtasks"

    todo_id: Mapped[str] = mapped_column(
        Text, ForeignKey("todos.id", ondelete="CASCADE"), nullable=False
    )
    id: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("todo_id", "id"),
        UniqueConstraint("todo_id", "position", deferrable=True, initially="DEFERRED"),
    )


class TodoTriggerSubscriptionRow(Base):
    """One trigger watch on a todo: which event wakes it, under what conditions, to do what."""

    __tablename__ = "todo_trigger_subscriptions"

    todo_id: Mapped[str] = mapped_column(
        Text, ForeignKey("todos.id", ondelete="CASCADE"), nullable=False
    )
    id: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_name: Mapped[str] = mapped_column(Text, nullable=False)
    account_id: Mapped[str | None] = mapped_column(Text)
    conditions: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="[]",
        comment="The watch's field conditions, compared as a set and written whole with it",
    )
    match: Mapped[str] = mapped_column(Text, nullable=False, server_default="all")
    action: Mapped[str] = mapped_column(Text, nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="900")
    resolution: Mapped[str] = mapped_column(Text, nullable=False)
    composio_trigger_ids: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    trigger_data: Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="{}",
        comment="The trigger's provider-specific config, shaped by trigger_name, read whole",
    )
    gate: Mapped[dict[str, object] | None] = mapped_column(
        JSONB,
        comment="The authored or system gate (a kind-discriminated union with a condition tree)",
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    max_fires: Mapped[int | None] = mapped_column(Integer)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fire_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("todo_id", "id"),
        one_of("match", members(ConditionMatch)),
        one_of("action", members(SubscriptionAction)),
        one_of("resolution", members(SubscriptionResolution)),
        one_of("status", members(TriggerSubscriptionStatus)),
        CheckConstraint("fire_count >= 0", name="fire_count_not_negative"),
        CheckConstraint("cooldown_seconds >= 0", name="cooldown_seconds_not_negative"),
        Index("ix_todo_trigger_subscriptions_id", "id"),
        Index(
            "ix_todo_trigger_subscriptions_composio_trigger_ids",
            "composio_trigger_ids",
            postgresql_using="gin",
        ),
        Index("ix_todo_trigger_subscriptions_trigger_name_status", "trigger_name", "status"),
        Index(
            "ix_todo_trigger_subscriptions_expires_at",
            "expires_at",
            postgresql_where=text("expires_at IS NOT NULL"),
        ),
    )


class NoteRow(Base):
    """A user's note, as rich content plus its plaintext for search."""

    __tablename__ = "notes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    content: Mapped[str] = mapped_column(Text, nullable=False)
    plaintext: Mapped[str] = mapped_column(Text, nullable=False)
    auto_created: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    needs_reindex: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at_column()
    search_tsv: Mapped[str | None] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', plaintext)", persisted=True)
    )

    __table_args__ = (
        object_id(),
        Index("ix_notes_user_id_created_at", "user_id", text("created_at DESC")),
        Index("ix_notes_user_id_auto_created", "user_id", "auto_created"),
        Index("ix_notes_search_tsv", "search_tsv", postgresql_using="gin"),
    )


class ReminderRow(Base):
    """A one-off or recurring reminder the scheduler fires as a notification."""

    __tablename__ = "reminders"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    agent: Mapped[str] = mapped_column(Text, nullable=False)
    repeat: Mapped[str | None] = mapped_column(Text)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="scheduled")
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_occurrences: Mapped[int | None] = mapped_column(Integer)
    stop_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # References conversations once they live in Postgres; the conversation port adds the key.
    source_conversation_id: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable=False,
        comment="What the reminder says (title and body for a static reminder), written whole",
    )
    pause_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("agent", members(AgentType)),
        one_of("status", members(ScheduledTaskStatus)),
        one_of("pause_reason", members(DeactivationReason)),
        Index("ix_reminders_user_id_status", "user_id", "status"),
        Index("ix_reminders_status_scheduled_at", "status", "scheduled_at"),
        Index("ix_reminders_scheduled_at", "scheduled_at"),
        Index(
            "ix_reminders_source_conversation_id",
            "source_conversation_id",
            postgresql_where=text("source_conversation_id IS NOT NULL"),
        ),
    )


class CalendarPreferencesRow(Base):
    """The calendars a user chose to surface in the app: one row per user."""

    __tablename__ = "calendar"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    selected_calendars: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (object_id(), UniqueConstraint("user_id"))
