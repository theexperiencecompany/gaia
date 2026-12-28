"""Todos with their subtasks and trigger watches, projects, notes, reminders and calendar picks."""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped

from app.constants.timeline import Kind, Result, Why
from app.constants.todos import InboxDeskAsk, TodoCompleter, WaitingOn
from app.constants.workflows import WorkflowDelivery
from app.db.postgresql import Base
from app.db.tables.column_kinds import IdIssuer, external_id
from app.db.tables.columns import (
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
from app.db.timeline_rules import NotRecorded, Records, RecordsWork, Via
from app.db.typed_sql import typed_sql
from app.models.scheduler_models import DeactivationReason, ScheduledTaskStatus
from app.models.todo_models import ExternalRefSource, Priority
from app.models.trigger_configs import TODO_TRIGGER_NAMES
from app.models.trigger_subscription_models import (
    ConditionMatch,
    SubscriptionAction,
    SubscriptionResolution,
    TriggerSubscriptionStatus,
)

NEWEST_FIRST = "created_at DESC"
TODO_ID = "todos.id"


#: An open todo: the scope of the one-open-todo-per-outside-object rule.
_OPEN_EXTERNAL_REF = "external_ref_id IS NOT NULL AND completed = false"


class ProjectRow(Base):
    """A user's todo project; the default one is the Inbox."""

    __tablename__ = "projects"
    timeline = Records("project", name="name", changes=["name"])

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    color: Mapped[str | None] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        not_blank("description"),
        owner_key(),
        object_id(),
        Index("ix_projects_user_id_created_at", "user_id", text(NEWEST_FIRST)),
        # One Inbox per user: Mongo never held it, and 40 accounts ended up with two or more.
        Index(
            "uq_projects_user_id_inbox",
            "user_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
        Index("ix_projects_user_id_name", "user_id", "name"),
    )


class TodoRow(Base):
    """A todo; tracked todos also carry their schedule, open state and note bodies."""

    __tablename__ = "todos"
    timeline = Records(
        "todo",
        name="title",
        changes=[
            "title",
            "completed",
            "completed_by",
            "due_date",
            "priority",
            "recurrence",
            "expires_at",
            "pause_reason",
            "waiting_on",
            "delivery",
            "project_id",
            "workflow_id",
        ],
        mentions=["description"],
        schedule=["scheduled_at"],
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    labels: Mapped[list[str]] = mapped_column(array_of(Text), nullable=False, server_default="{}")
    due_date: Mapped[datetime | None] = mapped_column(AwareDateTime())
    due_date_timezone: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(Text, nullable=False, server_default="none")
    project_id: Mapped[str | None] = mapped_column(Text)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    workflow_id: Mapped[str | None] = mapped_column(Text)
    vfs_path: Mapped[str | None] = mapped_column(Text)
    scheduled_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    recurrence: Mapped[str | None] = mapped_column(Text)
    gaia_retry_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    expires_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    parent_todo_id: Mapped[str | None] = mapped_column(Text)
    delivery: Mapped[str] = mapped_column(Text, nullable=False, server_default="now")
    reads_only_from_apps: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    pause_reason: Mapped[str | None] = mapped_column(Text)
    paused_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    waiting_on: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    completed_by: Mapped[str | None] = mapped_column(Text)
    canvas_content: Mapped[str | None] = mapped_column(Text)
    activity_content: Mapped[str | None] = mapped_column(Text)
    observations_content: Mapped[str | None] = mapped_column(Text)
    log_content: Mapped[str | None] = mapped_column(Text)
    source_conversation_id: Mapped[str | None] = mapped_column(Text)
    worded_through_seq: Mapped[int | None] = mapped_column(
        Integer, comment="The last log entry of source_conversation_id when GAIA made the todo"
    )
    external_ref_source: Mapped[str | None] = mapped_column(Text)
    external_ref_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.INTEGRATION))
    external_ref_account: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()
    activity_at: Mapped[datetime] = mapped_column(
        AwareDateTime(),
        nullable=False,
        server_default=typed_sql(func.now()),
        comment="When the user or GAIA last acted on the todo; a note repair leaves it",
    )

    __table_args__ = (
        not_blank("description"),
        not_blank("activity_content"),
        owner_key(),
        owned_reference(
            "source_conversation_id",
            "conversations",
            OnDelete.SET_NULL,
            parent_key="conversation_id",
        ),
        owned_reference("parent_todo_id", "todos", OnDelete.CASCADE),
        owned_reference("workflow_id", "workflows", OnDelete.SET_NULL),
        owned_reference("project_id", "projects", OnDelete.SET_NULL),
        object_id(),
        one_of("priority", members(Priority)),
        one_of("delivery", members(WorkflowDelivery)),
        one_of("pause_reason", members(DeactivationReason)),
        one_of("waiting_on", members(WaitingOn)),
        one_of("completed_by", members(TodoCompleter)),
        one_of("external_ref_source", members(ExternalRefSource)),
        CheckConstraint(
            "(external_ref_source IS NULL) = (external_ref_id IS NULL)"
            " AND (external_ref_account IS NULL OR external_ref_id IS NOT NULL)",
            name="external_ref_whole",
        ),
        CheckConstraint("external_ref_id <> ''", name="external_ref_id_not_empty"),
        CheckConstraint(
            "pause_reason IS NOT NULL OR paused_at IS NULL", name="paused_at_only_while_paused"
        ),
        CheckConstraint("completed = (completed_at IS NOT NULL)", name="completed_has_its_time"),
        CheckConstraint(
            "NOT completed OR (scheduled_at IS NULL AND waiting_on IS NULL)",
            name="completed_has_no_next_step",
        ),
        Index("ix_todos_user_id_created_at", "user_id", text(NEWEST_FIRST)),
        Index("ix_todos_user_id_due_date", "user_id", "due_date"),
        Index(
            "ix_todos_user_id_due_date_created_at",
            "user_id",
            "due_date",
            text(NEWEST_FIRST),
            postgresql_where=text("due_date IS NOT NULL"),
        ),
        Index("ix_todos_user_id_completed_created_at", "user_id", "completed", text(NEWEST_FIRST)),
        Index("ix_todos_user_id_completed_due_date", "user_id", "completed", "due_date"),
        Index("ix_todos_user_id_completed_completed_at", "user_id", "completed", "completed_at"),
        Index("ix_todos_user_id_priority_created_at", "user_id", "priority", text(NEWEST_FIRST)),
        Index("ix_todos_project_id_completed", "project_id", "completed"),
        Index("ix_todos_project_id_due_date", "project_id", "due_date"),
        Index("ix_todos_labels", "labels", postgresql_using="gin"),
        Index(
            "ix_todos_scheduled_at_gaia_retry_count",
            "scheduled_at",
            "gaia_retry_count",
            postgresql_where=text("completed = false AND pause_reason IS NULL"),
        ),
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
    timeline = Records(
        "todo_step", name="title", changes=["completed"], owner=Via("todo_id", "todos")
    )

    todo_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TODO_ID, ondelete="CASCADE"), nullable=False
    )
    id: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("todo_id", "id"),
        UniqueConstraint("todo_id", "position", deferrable=True, initially="DEFERRED"),
    )


class TodoReferenceRow(Base):
    """A past tracked todo a todo builds on; the link goes with either todo, and position keeps the order given."""

    __tablename__ = "todo_references"
    timeline = NotRecorded("which past todos a todo builds on")

    todo_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TODO_ID, ondelete="CASCADE"), nullable=False
    )
    referenced_todo_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TODO_ID, ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("todo_id", "referenced_todo_id"),
        Index("ix_todo_references_referenced_todo_id", "referenced_todo_id"),
    )


class TodoInboxDeskAccountRow(Base):
    """An Inbox desk's cursor for one Gmail account: the last Unix second it processed."""

    __tablename__ = "todo_inbox_desk_accounts"
    timeline = NotRecorded("how far an inbox was read")

    todo_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TODO_ID, ondelete="CASCADE"), nullable=False
    )
    account: Mapped[str] = mapped_column(Text, nullable=False)
    processed_at: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (PrimaryKeyConstraint("todo_id", "account"),)


class TodoInboxDeskQuestionRow(Base):
    """A question an Inbox desk asks once ever, and the day it first asked it."""

    __tablename__ = "todo_inbox_desk_questions"
    timeline = NotRecorded("a question already asked once; the ask is recorded")

    todo_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TODO_ID, ondelete="CASCADE"), nullable=False
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    asked_on: Mapped[date] = mapped_column(Date, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("todo_id", "question"),
        one_of("question", members(InboxDeskAsk)),
    )


class TodoTriggerSubscriptionRow(Base):
    """One trigger watch on a todo: which event wakes it, under what conditions, to do what."""

    __tablename__ = "todo_trigger_subscriptions"
    timeline = Records(
        "watch",
        keeps_name=True,
        name="trigger_name",
        changes=["status", "expires_at", "max_fires", "todo_id"],
        mentions=["conditions", "match", "gate"],
        owner=Via("todo_id", "todos"),
    )

    todo_id: Mapped[str] = mapped_column(
        Text, ForeignKey(TODO_ID, ondelete="CASCADE"), nullable=False
    )
    id: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_name: Mapped[str] = mapped_column(Text, nullable=False)
    account_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey("user_integration_accounts.id", ondelete="CASCADE"),
        comment="GAIA's id of the one connected account whose events fire it; NULL watches every account",
    )
    conditions: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="The watch's field conditions, compared as a set and written whole with it",
    )
    match: Mapped[str] = mapped_column(Text, nullable=False, server_default="all")
    action: Mapped[str] = mapped_column(Text, nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="900")
    repeat_cooldown: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="Which payload fields name an event's subject and how long one subject's fire "
        "holds off its repeats, written whole; the holds are todo_watch_repeat_claims",
    )
    resolution: Mapped[str] = mapped_column(Text, nullable=False)
    composio_trigger_ids: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    trigger_data: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="{}",
        comment="The trigger's provider-specific config, shaped by trigger_name, read whole",
    )
    gate: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="The authored or system gate (a kind-discriminated union with a condition tree), "
        "written whole; its skip count and recent skips are gate_skipped_count and "
        "todo_watch_gate_skips",
    )
    gate_skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    max_fires: Mapped[int | None] = mapped_column(Integer)
    expires_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    fire_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_event_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("todo_id", "id"),
        one_of("trigger_name", TODO_TRIGGER_NAMES),
        one_of("match", members(ConditionMatch)),
        one_of("action", members(SubscriptionAction)),
        one_of("resolution", members(SubscriptionResolution)),
        one_of("status", members(TriggerSubscriptionStatus)),
        CheckConstraint("fire_count >= 0", name="fire_count_not_negative"),
        CheckConstraint("gate_skipped_count >= 0", name="gate_skipped_count_not_negative"),
        CheckConstraint("cooldown_seconds >= 0", name="cooldown_seconds_not_negative"),
        Index("ix_todo_trigger_subscriptions_id", "id"),
        Index(
            "ix_todo_trigger_subscriptions_account_id",
            "account_id",
            postgresql_where=text("account_id IS NOT NULL"),
        ),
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


class TodoTriggerSubscriptionGateSkipRow(Base):
    """One event a watch's gate kept from running its todo; only the newest few are kept."""

    __tablename__ = "todo_watch_gate_skips"
    timeline = RecordsWork(
        Kind.TODO_SKIPPED,
        key=["id"],
        on="todo_id",
        name=Via("todo_id", "todos", take="title"),
        owner=Via("todo_id", "todos"),
        state=[],
        results={"": Result.NOTHING},
        state_reasons={"": Why.FILTERED_OUT},
        may_take_seconds=None,
        started="at",
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    todo_id: Mapped[str] = mapped_column(Text, nullable=False)
    subscription_id: Mapped[str] = mapped_column(Text, nullable=False)
    event: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    certainty: Mapped[float | None] = mapped_column(Float())

    __table_args__ = (
        ForeignKeyConstraint(
            ["todo_id", "subscription_id"],
            ["todo_trigger_subscriptions.todo_id", "todo_trigger_subscriptions.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("certainty BETWEEN 0 AND 1", name="certainty_is_a_probability"),
        Index(
            "ix_todo_watch_gate_skips_todo_id_subscription_id_id",
            "todo_id",
            "subscription_id",
            "id",
        ),
    )


class TodoWatchRepeatClaimRow(Base):
    """When one subject last fired a watch with a repeat hold; a claim older than the hold is stale."""

    __tablename__ = "todo_watch_repeat_claims"
    timeline = NotRecorded("keeps one event from waking a todo twice")

    todo_id: Mapped[str] = mapped_column(Text, nullable=False)
    subscription_id: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(
        Text, nullable=False, comment="Digest of the subject's key fields"
    )
    claimed_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("todo_id", "subscription_id", "subject"),
        ForeignKeyConstraint(
            ["todo_id", "subscription_id"],
            ["todo_trigger_subscriptions.todo_id", "todo_trigger_subscriptions.id"],
            ondelete="CASCADE",
        ),
    )


class NoteRow(Base):
    """A user's note, as rich content plus its plaintext for search."""

    __tablename__ = "notes"
    timeline = Records("note", mentions=["content"])

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    content: Mapped[str] = mapped_column(Text, nullable=False)
    plaintext: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        Index("ix_notes_user_id_created_at", "user_id", text(NEWEST_FIRST)),
    )


class ReminderRow(Base):
    """A one-off or recurring reminder the scheduler fires as a notification."""

    __tablename__ = "reminders"
    timeline = Records(
        "reminder",
        name="title",
        changes=["title", "status", "repeat", "timezone", "stop_after", "pause_reason"],
        mentions=["body"],
        schedule=["scheduled_at"],
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    repeat: Mapped[str | None] = mapped_column(Text)
    scheduled_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="scheduled")
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_occurrences: Mapped[int | None] = mapped_column(Integer)
    stop_after: Mapped[datetime | None] = mapped_column(AwareDateTime())
    source_conversation_id: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        comment="What the reminder says, written and read whole; title and body surface below",
    )
    title: Mapped[str | None] = mapped_column(Text, Computed("payload ->> 'title'", persisted=True))
    body: Mapped[str | None] = mapped_column(Text, Computed("payload ->> 'body'", persisted=True))
    pause_reason: Mapped[str | None] = mapped_column(Text)
    paused_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference(
            "source_conversation_id",
            "conversations",
            OnDelete.SET_NULL,
            parent_key="conversation_id",
        ),
        object_id(),
        owner_key(),
        one_of("status", members(ScheduledTaskStatus)),
        one_of("pause_reason", members(DeactivationReason)),
        CheckConstraint(
            "status = 'paused' OR paused_at IS NULL", name="paused_at_only_while_paused"
        ),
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
    timeline = Records("calendar_choice", changes=["selected_calendars"], id="user_id")

    user_id: Mapped[str] = user_id_column()
    selected_calendars: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (PrimaryKeyConstraint("user_id"),)
