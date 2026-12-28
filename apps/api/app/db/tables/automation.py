"""Workflows with their steps, runs and playbooks, waits, skills, and the per-tool classifier caches."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    column,
    text,
)
from sqlalchemy.orm import Mapped

from app.agents.skills.models import SkillSource
from app.constants.notifications import NotificationChannel
from app.constants.timeline import RUN_MAY_TAKE_SECONDS, Kind, Result, Why
from app.constants.waits import AskAnnouncement, WaitCondition, WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.db.postgresql import Base
from app.db.tables.column_kinds import (
    Author,
    Process,
    Reader,
    free_label,
    process_id,
    recorded_fact,
)
from app.db.tables.columns import (
    INTEGRATIONS_ID,
    USERS_ID,
    AwareDateTime,
    OnDelete,
    array_of,
    created_at_column,
    jsonb,
    literal_members,
    mapped_column,
    members,
    object_id,
    one_of,
    owned_reference,
    owner_key,
    system_owned_user_id_column,
    updated_at_column,
    user_id_column,
)
from app.db.tables.timeline_reasons import RUN_REASONS, RUN_RESULTS
from app.db.timeline_rules import NotRecorded, Records, RecordsWork, Via
from app.models.field_types import CLASSIFIER_FINGERPRINT_SHAPE
from app.models.playbook_models import PlaybookRunStatus
from app.models.scheduler_models import DeactivationReason, ScheduledTaskStatus
from app.models.trigger_configs import TRIGGER_CONFIG_CLASSES
from app.models.workflow_execution_models import (
    SKIP_END_REASONS,
    RunEndReason,
    RunMode,
    RunPathReason,
    WorkflowExecution,
)
from app.models.workflow_models import TriggerType, WorkflowOrigin

NEWEST_FIRST = "created_at DESC"
LATEST_START_FIRST = "started_at DESC"


#: The workflows table's key, which steps, runs, playbooks and linked todos reference.
_WORKFLOWS_ID = "workflows.id"
#: The predicate of ix_workflow_executions_with_trace; a query reads it verbatim to use the index.
TRACED_RUN = "jsonb_array_length(trace) > 0"
#: The end reasons of a fire refused before it ran, as the skipped-run CHECK lists them.
_SKIP_END_REASONS = ", ".join(f"'{reason.value}'" for reason in sorted(SKIP_END_REASONS))
#: A run's duration, derived so it can never disagree with its two timestamps.
RUN_DURATION_SECONDS = "extract(epoch FROM completed_at - started_at)"


class WorkflowRow(Base):
    """A workflow: what to run, what starts it, and how its results reach the user."""

    __tablename__ = "workflows"
    timeline = Records(
        "workflow",
        name="title",
        changes=[
            "status",
            "activated",
            "deactivated_reason",
            "error_message",
            "trigger_type",
            "trigger_name",
            "trigger_cron_expression",
            "trigger_timezone",
            "stop_after",
            "max_occurrences",
            "delivery",
            "delivery_channel",
            "blocked_on_integrations",
        ],
        mentions=["prompt", "gate", "trigger_data"],
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str | None] = system_owned_user_id_column()
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    prompt: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    icon: Mapped[str | None] = mapped_column(Text)
    icon_color: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="scheduled")
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_occurrences: Mapped[int | None] = mapped_column(Integer)
    stop_after: Mapped[datetime | None] = mapped_column(AwareDateTime())
    trigger_type: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_name: Mapped[str | None] = mapped_column(Text)
    trigger_data: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="The integration trigger's provider config, a union keyed by trigger_name, read whole",
    )
    trigger_composio_trigger_ids: Mapped[list[str] | None] = mapped_column(array_of(Text))
    trigger_cron_expression: Mapped[str | None] = mapped_column(Text)
    trigger_timezone: Mapped[str | None] = mapped_column(Text)
    trigger_next_run: Mapped[datetime | None] = mapped_column(AwareDateTime())
    trigger_last_event_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    gate: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="The authored or system gate (a kind-discriminated union with a condition tree), "
        "written whole; its skip count and recent skips are gate_skipped_count and workflow_gate_skips",
    )
    gate_skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    activated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    deactivated_reason: Mapped[str | None] = mapped_column(Text)
    deactivated_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    delivery: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_channel: Mapped[str | None] = mapped_column(Text)
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_explore: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    slug: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(Text, ForeignKey(USERS_ID, ondelete="SET NULL"))
    error_message: Mapped[str | None] = mapped_column(Text)
    is_todo_workflow: Mapped[bool] = mapped_column(
        Boolean, Computed("source_todo_id IS NOT NULL", persisted=True), nullable=False
    )
    source_todo_id: Mapped[str | None] = mapped_column(Text)
    created_via: Mapped[str | None] = mapped_column(Text, **recorded_fact(Reader.OPERATOR_QUERIES))
    source_conversation_id: Mapped[str | None] = mapped_column(Text)
    worded_through_seq: Mapped[int | None] = mapped_column(
        Integer,
        server_default="0",
        comment="The last log entry of source_conversation_id when GAIA wrote the title or"
        " description; NULL while they are the user's or our code's. The default trusts nothing",
    )
    titled_by_gaia: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default="false",
        comment="GAIA has reworded the title of a description that is the user's",
    )
    source_integration: Mapped[str | None] = mapped_column(Text)
    system_workflow_key: Mapped[str | None] = mapped_column(Text)
    integration_ids: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    blocked_on_integrations: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    last_playbook_discard: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(),
        comment="The last playbook the worker dropped and why, set and cleared whole",
    )
    use_case_categories: Mapped[list[str] | None] = mapped_column(array_of(Text))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owner_key(),
        owned_reference("source_todo_id", "todos", OnDelete.CASCADE, use_alter=True),
        owned_reference(
            "source_conversation_id",
            "conversations",
            OnDelete.SET_NULL,
            parent_key="conversation_id",
        ),
        one_of("status", members(ScheduledTaskStatus)),
        one_of("trigger_type", members(TriggerType)),
        one_of("trigger_name", TRIGGER_CONFIG_CLASSES),
        one_of("deactivated_reason", members(DeactivationReason)),
        one_of("delivery", members(WorkflowDelivery)),
        one_of("delivery_channel", members(NotificationChannel)),
        CheckConstraint(
            "delivery_channel IS NULL OR delivery = 'now'", name="delivery_channel_only_now"
        ),
        one_of("created_via", members(WorkflowOrigin)),
        CheckConstraint("NOT (is_explore AND activated)", name="explore_never_activated"),
        CheckConstraint(
            "NOT activated OR deactivated_at IS NULL", name="deactivated_at_only_while_off"
        ),
        CheckConstraint("user_id IS NOT NULL OR is_explore", name="owner_unless_explore"),
        CheckConstraint(
            "created_via IS DISTINCT FROM 'todo_requested' OR source_todo_id IS NOT NULL",
            name="todo_workflow_has_its_todo",
        ),
        CheckConstraint("gate_skipped_count >= 0", name="gate_skipped_count_not_negative"),
        Index("ix_workflows_user_id_created_at", "user_id", text(NEWEST_FIRST)),
        Index("ix_workflows_user_id_updated_at", "user_id", text("updated_at DESC")),
        Index(
            "ix_workflows_user_id_activated_created_at",
            "user_id",
            "activated",
            text(NEWEST_FIRST),
        ),
        Index(
            "ix_workflows_user_id_activated_trigger_type",
            "user_id",
            "activated",
            "trigger_type",
        ),
        Index(
            "ix_workflows_activated_trigger_type_trigger_next_run",
            "activated",
            "trigger_type",
            "trigger_next_run",
        ),
        Index("ix_workflows_is_public_created_at", "is_public", text(NEWEST_FIRST)),
        Index("ix_workflows_status_updated_at", "status", "updated_at"),
        Index(
            "ix_workflows_trigger_composio_trigger_ids",
            "trigger_composio_trigger_ids",
            postgresql_using="gin",
        ),
        Index(
            "ix_workflows_created_by",
            "created_by",
            postgresql_where=text("created_by IS NOT NULL"),
        ),
        Index(
            "ix_workflows_source_todo_id",
            "source_todo_id",
            "user_id",
            postgresql_where=text("source_todo_id IS NOT NULL"),
        ),
        Index(
            "ix_workflows_user_id_system_workflow_key",
            "user_id",
            "system_workflow_key",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("system_workflow_key IS NOT NULL"),
        ),
        Index(
            "ix_workflows_slug",
            "slug",
            unique=True,
            postgresql_where=text("is_public AND slug IS NOT NULL"),
        ),
        Index("ix_workflows_explore", "id", postgresql_where=text("is_explore IS TRUE")),
    )


class WorkflowStepRow(Base):
    """One step of a workflow, in the order the workflow runs them."""

    __tablename__ = "workflow_steps"
    timeline = NotRecorded("its workflow's own change says the steps were rewritten")

    workflow_id: Mapped[str] = mapped_column(
        Text, ForeignKey(_WORKFLOWS_ID, ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="general", **free_label(Author.MODEL)
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("workflow_id", "position"),
        UniqueConstraint("workflow_id", "id"),
        CheckConstraint("id <> ''", name="id_not_empty"),
    )


class WorkflowGateSkipRow(Base):
    """One event a workflow's gate kept from running it; only the newest few are kept."""

    __tablename__ = "workflow_gate_skips"
    timeline = RecordsWork(
        Kind.WORKFLOW_SKIPPED,
        key=["id"],
        on="workflow_id",
        name=Via("workflow_id", "workflows", take="title"),
        owner=Via("workflow_id", "workflows"),
        state=[],
        results={"": Result.NOTHING},
        state_reasons={"": Why.FILTERED_OUT},
        may_take_seconds=None,
        started="at",
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(
        Text, ForeignKey(_WORKFLOWS_ID, ondelete="CASCADE"), nullable=False
    )
    event: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    certainty: Mapped[float | None] = mapped_column(Float())

    __table_args__ = (
        CheckConstraint("certainty BETWEEN 0 AND 1", name="certainty_is_a_probability"),
        Index("ix_workflow_gate_skips_workflow_id_id", "workflow_id", "id"),
    )


class WorkflowExecutionRow(Base):
    """One run of a workflow, with the tool calls it made."""

    __tablename__ = "workflow_executions"
    timeline = RecordsWork(
        Kind.WORKFLOW_RAN,
        key=["execution_id"],
        on="workflow_id",
        name=Via("workflow_id", "workflows", take="title"),
        state=["status"],
        results=RUN_RESULTS,
        reason="end_reason",
        reasons=RUN_REASONS,
        error="error_message",
        started="started_at",
        ended="completed_at",
        due="scheduled_for",
        may_take_seconds=RUN_MAY_TAKE_SECONDS,
        details=["trigger_type", "end_reason", "delivery", "conversation_id"],
    )

    execution_id: Mapped[str] = mapped_column(Text, nullable=False)
    workflow_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="running")
    started_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    duration_seconds: Mapped[float | None] = mapped_column(
        Numeric(asdecimal=False), Computed(RUN_DURATION_SECONDS, persisted=True)
    )
    conversation_id: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    trigger_type: Mapped[str] = mapped_column(Text, nullable=False, server_default="manual")
    end_reason: Mapped[str | None] = mapped_column(Text)
    run_mode: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="agent", **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    playbook_id: Mapped[str | None] = mapped_column(Text)
    playbook_reason: Mapped[str | None] = mapped_column(
        Text, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    scheduled_for: Mapped[datetime | None] = mapped_column(AwareDateTime())
    delivery: Mapped[str | None] = mapped_column(Text)
    notification_id: Mapped[str | None] = mapped_column(Text)
    trace: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="The run's tool calls in order, written once at completion and read whole",
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference(
            "conversation_id", "conversations", OnDelete.SET_NULL, parent_key="conversation_id"
        ),
        owned_reference("workflow_id", "workflows", OnDelete.CASCADE),
        owned_reference("playbook_id", "playbooks", OnDelete.SET_NULL, parent_key="playbook_id"),
        owned_reference(
            "notification_id", "notifications", OnDelete.SET_NULL, parent_key="notification_id"
        ),
        one_of("status", literal_members(WorkflowExecution, "status")),
        one_of("trigger_type", members(TriggerType)),
        one_of("end_reason", members(RunEndReason)),
        one_of("run_mode", members(RunMode)),
        one_of("playbook_reason", members(RunPathReason)),
        one_of("delivery", members(WorkflowDelivery)),
        CheckConstraint(
            "(status = 'running') = (completed_at IS NULL)", name="running_until_completed"
        ),
        CheckConstraint(
            "(status IN ('running', 'success')) = (end_reason IS NULL)",
            name="end_reason_unless_running_or_success",
        ),
        CheckConstraint(
            f"(status = 'skipped') = (end_reason IN ({_SKIP_END_REASONS}))",
            name="skip_reason_only_when_skipped",
        ),
        CheckConstraint(
            "end_reason IS NULL OR (status = 'stopped') = (end_reason = 'stopped_by_user')",
            name="stopped_only_by_user",
        ),
        CheckConstraint(
            "status <> 'skipped' OR completed_at = started_at", name="skipped_never_ran"
        ),
        PrimaryKeyConstraint("execution_id"),
        owner_key("execution_id"),
        Index(
            "ix_workflow_executions_workflow_id_user_id_started_at",
            "workflow_id",
            "user_id",
            text(LATEST_START_FIRST),
        ),
        Index("ix_workflow_executions_workflow_id_status", "workflow_id", "status"),
        Index("ix_workflow_executions_user_id_started_at", "user_id", text(LATEST_START_FIRST)),
        # A workflow's runs with a trace: most of a busy workflow's runs have none to skip.
        Index(
            "ix_workflow_executions_with_trace",
            "workflow_id",
            "user_id",
            text(LATEST_START_FIRST),
            postgresql_where=text(TRACED_RUN),
        ),
        Index(
            "ix_workflow_executions_conversation_id",
            "conversation_id",
            postgresql_where=text("conversation_id IS NOT NULL"),
        ),
    )


class PlaybookRow(Base):
    """The frozen tool-call sequence a workflow replays instead of running the agent."""

    __tablename__ = "playbooks"
    timeline = NotRecorded("GAIA's own notes on how to repeat a run; the run itself is recorded")

    playbook_id: Mapped[str] = mapped_column(Text, nullable=False)
    workflow_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    description: Mapped[str] = mapped_column(Text, nullable=False)
    steps: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        comment="The authored steps (tool and for_each union, nested), replaced whole per revision",
    )
    workflow_hash: Mapped[str] = mapped_column(Text, nullable=False)
    #: The run that wrote it, so its own later decline is not a second decision; NULL for a recipe.
    authored_run_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.AGENT_RUN))
    last_run_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="not_run")
    last_run_reason: Mapped[str | None] = mapped_column(Text, **free_label(Author.RUN_CHECK))
    suspect_streak: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    heal_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("workflow_id", "workflows", OnDelete.CASCADE),
        one_of("last_run_status", members(PlaybookRunStatus)),
        PrimaryKeyConstraint("playbook_id"),
        owner_key("playbook_id"),
        UniqueConstraint("workflow_id", "user_id"),
        Index("ix_playbooks_user_id", "user_id"),
    )


#: The column each condition's subject is stored in: a key to its kind's table.
WAIT_SUBJECT_COLUMNS: dict[WaitCondition, str] = {
    WaitCondition.INTEGRATION_CONNECTED: "subject_integration_id",
    WaitCondition.WORKFLOW_TRIGGER_CONFIGURED: "subject_workflow_id",
    WaitCondition.QUESTION_ANSWERED: "subject_conversation_id",
}
#: The column each kind of waiter is stored in: a key to its kind's table.
WAITER_COLUMNS: dict[WaiterKind, str] = {
    WaiterKind.CHAT: "waiter_conversation_id",
    WaiterKind.TODO: "waiter_todo_id",
    WaiterKind.WORKFLOW: "waiter_workflow_id",
}
_SUBJECT_KEYS = tuple(WAIT_SUBJECT_COLUMNS.values())


class WaitRow(Base):
    """A waiter to pick back up once the user does what GAIA asked, live for its condition's TTL per ask."""

    __tablename__ = "waits"
    timeline = RecordsWork(
        Kind.QUESTION_ASKED,
        key=["id"],
        on="id",
        name="subject_name",
        state=[],
        results={"": Result.OPEN},
        state_reasons={"": Why.AWAITING_ANSWER},
        may_take_seconds=None,
        ends_when_deleted=True,
        details=["condition", "waiter", "waiter_workflow_id", "waiter_todo_id"],
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    condition: Mapped[str] = mapped_column(Text, nullable=False)
    subject_integration_id: Mapped[str | None] = mapped_column(Text)
    subject_workflow_id: Mapped[str | None] = mapped_column(Text)
    subject_conversation_id: Mapped[str | None] = mapped_column(Text)
    subject_name: Mapped[str] = mapped_column(Text, nullable=False)
    waiter: Mapped[str] = mapped_column(Text, nullable=False)
    waiter_conversation_id: Mapped[str | None] = mapped_column(Text)
    waiter_todo_id: Mapped[str | None] = mapped_column(Text)
    waiter_workflow_id: Mapped[str | None] = mapped_column(Text)
    stream_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.AGENT_RUN))
    #: The bot chat a question was sent to, where a reply answers it.
    reply_to: Mapped[str | None] = mapped_column(Text)
    #: The name a question is about, as the user would say it; naming it answers it.
    about: Mapped[str | None] = mapped_column(Text)
    #: The answers a question offered; an answer must be one of them.
    choices: Mapped[list[str]] = mapped_column(array_of(Text), nullable=False, server_default="{}")
    #: The integration whose sign-in this question rides with: telling that sign-in covers the question.
    connects_integration: Mapped[str | None] = mapped_column(Text)
    claimed_by: Mapped[str | None] = mapped_column(Text)
    claimed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    #: Where the ask stands in reaching the user: queued, held by an ask batch, or told. NULL: not an ask to tell.
    announcement: Mapped[str | None] = mapped_column(Text)
    announcement_claimed_by: Mapped[str | None] = mapped_column(Text)
    announcement_claimed_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("condition", members(WaitCondition)),
        one_of("waiter", members(WaiterKind)),
        one_of("announcement", members(AskAnnouncement)),
        # A held ask in the brief points at its wait.
        owner_key(),
        CheckConstraint("(claimed_by IS NULL) = (claimed_at IS NULL)", name="claim_whole"),
        CheckConstraint(
            "(announcement_claimed_by IS NULL) = (announcement_claimed_at IS NULL)",
            name="announcement_claim_whole",
        ),
        ForeignKeyConstraint(
            ["subject_integration_id"], [INTEGRATIONS_ID], ondelete=OnDelete.CASCADE.value
        ),
        owned_reference("subject_workflow_id", "workflows", OnDelete.CASCADE),
        owned_reference(
            "subject_conversation_id",
            "conversations",
            OnDelete.CASCADE,
            parent_key="conversation_id",
        ),
        owned_reference(
            "waiter_conversation_id",
            "conversations",
            OnDelete.CASCADE,
            parent_key="conversation_id",
        ),
        owned_reference("waiter_todo_id", "todos", OnDelete.CASCADE),
        owned_reference("waiter_workflow_id", "workflows", OnDelete.CASCADE),
        CheckConstraint(
            f"num_nonnulls({', '.join(_SUBJECT_KEYS)}) = 1 AND "
            + " AND ".join(
                f"(condition = '{condition.value}' OR {column} IS NULL)"
                for condition, column in WAIT_SUBJECT_COLUMNS.items()
            ),
            name="subject_shape",
        ),
        CheckConstraint(
            f"num_nonnulls({', '.join(WAITER_COLUMNS.values())}) = 1 AND "
            + " AND ".join(
                f"(waiter = '{kind.value}' OR {column} IS NULL)"
                for kind, column in WAITER_COLUMNS.items()
            ),
            name="waiter_shape",
        ),
        # Nulls count as equal, so the kinds a wait does not name still repeat its key.
        UniqueConstraint(
            "user_id",
            "condition",
            *_SUBJECT_KEYS,
            "waiter",
            *WAITER_COLUMNS.values(),
            name="waits_key",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_waits_created_at", "created_at"),
        # The ask batch finds a user's queued or held asks.
        Index(
            "ix_waits_user_id_announcement",
            "user_id",
            "announcement",
            postgresql_where=text("announcement IN ('pending', 'claimed')"),
        ),
        # Each finder leads with the owner and one kind's key, and a parent's delete finds its waits by it.
        *(
            Index(
                f"ix_waits_user_id_{key}",
                "user_id",
                key,
                postgresql_where=column(key).is_not(None),
            )
            for key in (*_SUBJECT_KEYS, *WAITER_COLUMNS.values())
        ),
    )


class SkillRow(Base):
    """An installed agent skill: a user's own, or a system skill every user's agents load."""

    __tablename__ = "skills"
    timeline = Records(
        "skill", name="name", changes=["enabled", "source"], mentions=["body_content"]
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str | None] = system_owned_user_id_column()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    #: The integration whose agent runs the skill; NULL for the executor.
    integration_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE")
    )
    license: Mapped[str | None] = mapped_column(Text)
    compatibility: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict[str, str]] = mapped_column(
        jsonb(),
        name="metadata",
        nullable=False,
        server_default="{}",
        comment="Free-form frontmatter key-values from SKILL.md, read and written whole",
    )
    allowed_tools: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, server_default="{}"
    )
    body_content: Mapped[str | None] = mapped_column(Text)
    vfs_path: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    files: Mapped[list[str]] = mapped_column(array_of(Text), nullable=False, server_default="{}")
    installed_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("source", members(SkillSource)),
        # SKILL.md lives at /skills/<user>/<name>, so a name is the user's whatever agent runs it.
        UniqueConstraint("user_id", "name", postgresql_nulls_not_distinct=True),
        Index("ix_skills_integration_id_enabled_user_id", "integration_id", "enabled", "user_id"),
        Index("ix_skills_user_id_installed_at", "user_id", text("installed_at DESC")),
    )


class HilToolRiskRow(Base):
    """A cached destructiveness verdict for one custom-integration tool and description."""

    __tablename__ = "hil_tool_risk"
    timeline = NotRecorded("a cached verdict about a tool, not about a user")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    description_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_destructive: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    classified_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (object_id(), UniqueConstraint("tool_name", "description_hash"))


class ToolReadOnlyVerdictRow(Base):
    """A cached read-only verdict for one tool shape from one classifier, kept 30 days."""

    __tablename__ = "tool_read_only_verdicts"
    timeline = NotRecorded("a cached verdict about a tool, not about a user")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    tool_hash: Mapped[str] = mapped_column(Text, nullable=False)
    #: "<provider>:<model>:<prompt sha256>", from read_only.classifier_fingerprint.
    classifier: Mapped[str] = mapped_column(Text, nullable=False)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    read_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    classified_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        CheckConstraint(
            f"classifier ~ '{CLASSIFIER_FINGERPRINT_SHAPE}'", name="classifier_fingerprint"
        ),
        UniqueConstraint("tool_hash", "classifier"),
        Index("ix_tool_read_only_verdicts_classified_at", "classified_at"),
    )


class ToolOutputShapeRow(Base):
    """The observed output schema of one tool, and how often it was seen."""

    __tablename__ = "tool_output_shapes"
    timeline = NotRecorded("what a tool's output looks like, not about a user")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    #: The MCP integration whose server returned it; NULL for a catalog tool, shared by everyone.
    integration_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE")
    )
    output_schema: Mapped[dict[str, object]] = mapped_column(
        jsonb(),
        nullable=False,
        comment="The tool's observed output as a JSON-schema-like shape, replaced whole per call",
    )
    call_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_seen: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        UniqueConstraint("integration_id", "tool_name", postgresql_nulls_not_distinct=True),
    )
