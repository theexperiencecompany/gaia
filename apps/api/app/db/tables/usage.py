"""The per-call LLM cost ledger and the hourly feature-usage snapshots."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    text,
)
from sqlalchemy.orm import Mapped

from app.constants.chat import ConversationSource
from app.constants.llm import BackgroundCostChannel
from app.constants.llm_ledger import CacheBreak, LlmJob, LlmStep
from app.db.postgresql import Base
from app.db.tables.column_kinds import (
    IdIssuer,
    Process,
    external_id,
    process_id,
    provider_vocabulary,
)
from app.db.tables.columns import (
    USERS_ID,
    AwareDateTime,
    OnDelete,
    UsdAmount,
    created_at_column,
    jsonb,
    literal_members,
    mapped_column,
    members,
    object_id,
    one_of,
    owned_reference,
    updated_at_column,
    user_id_column,
)
from app.db.timeline_rules import NotRecorded
from app.models.llm_call_models import LLMCallDocument
from app.models.payment_models import PlanType


class LLMCallRow(Base):
    """One priced model call; counts, flags, timestamps and ids only, never prompt or completion text."""

    __tablename__ = "llm_calls"
    timeline = NotRecorded("what each model call cost; the work it was for is recorded")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_at: Mapped[datetime] = created_at_column()
    user_id: Mapped[str | None] = mapped_column(Text, ForeignKey(USERS_ID, ondelete="CASCADE"))
    # What the call was for; NULL only on rows older than the two labels.
    job: Mapped[str | None] = mapped_column(Text)
    step: Mapped[str | None] = mapped_column(Text)
    agent_name: Mapped[str] = mapped_column(Text, nullable=False)
    background: Mapped[bool] = mapped_column(Boolean, nullable=False)
    charge_to_budget: Mapped[bool] = mapped_column(Boolean, nullable=False)
    model_requested: Mapped[str] = mapped_column(Text, nullable=False)
    model_served: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(
        Text, **provider_vocabulary(IdIssuer.MODEL_PROVIDER)
    )
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cached_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    reasoning_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # What input_tokens is made of; the remainder is history. NULL where a call has no such parts.
    tool_schema_tokens: Mapped[int | None] = mapped_column(Integer)
    static_prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    new_content_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_break: Mapped[str | None] = mapped_column(Text)
    audio_seconds: Mapped[float] = mapped_column(
        Numeric(asdecimal=False), nullable=False, server_default="0"
    )
    # Exact in the database so a sum over a month never drifts; read back as a float.
    cost_usd: Mapped[float] = mapped_column(UsdAmount(), nullable=False, server_default="0")
    cost_source: Mapped[str] = mapped_column(Text, nullable=False)
    generation_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.MODEL_PROVIDER))
    finish_reason: Mapped[str | None] = mapped_column(
        Text, **provider_vocabulary(IdIssuer.MODEL_PROVIDER)
    )
    error_family: Mapped[str | None] = mapped_column(Text)
    conversation_id: Mapped[str | None] = mapped_column(Text)
    lane_thread: Mapped[str | None] = mapped_column(Text)
    # The message, to-do wake or fire the call was spent on, as conversation:log entry, through the
    # reply that delivers its work; the newest one's, when a reply delivers several.
    root_request_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.HTTP_REQUEST))
    workflow_id: Mapped[str | None] = mapped_column(Text)
    workflow_execution_id: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[str | None] = mapped_column(Text, **process_id(Process.ARQ_JOB))
    task_name: Mapped[str | None] = mapped_column(Text)
    cause_seq: Mapped[int | None] = mapped_column(Integer)
    channel: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    backfill_key: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        # The ledger outlives the conversations and runs it names: deleting one clears the id.
        owned_reference(
            "conversation_id", "conversations", OnDelete.SET_NULL, parent_key="conversation_id"
        ),
        owned_reference("workflow_id", "workflows", OnDelete.SET_NULL),
        owned_reference(
            "workflow_execution_id",
            "workflow_executions",
            OnDelete.SET_NULL,
            parent_key="execution_id",
        ),
        # A key with a NULL user_id goes unchecked, and an ownerless call runs in no one's chat.
        CheckConstraint(
            "user_id IS NOT NULL OR num_nulls(conversation_id, workflow_id, workflow_execution_id) = 3",
            name="run_ids_need_owner",
        ),
        one_of("job", members(LlmJob)),
        one_of("step", members(LlmStep)),
        one_of("cache_break", members(CacheBreak)),
        one_of("cost_source", literal_members(LLMCallDocument, "cost_source")),
        one_of("error_family", literal_members(LLMCallDocument, "error_family")),
        one_of("channel", (*members(ConversationSource), *members(BackgroundCostChannel))),
        Index(
            "ix_llm_calls_user_id_created_at",
            "user_id",
            "created_at",
            postgresql_include=["cost_usd"],
        ),
        Index(
            "ix_llm_calls_charged_user_id_created_at",
            "user_id",
            "created_at",
            postgresql_include=[
                "id",
                "root_request_id",
                "input_tokens",
                "output_tokens",
                "cached_tokens",
                "reasoning_tokens",
            ],
            postgresql_where=text("charge_to_budget"),
        ),
        Index(
            "ix_llm_calls_workflow_id_user_id",
            "workflow_id",
            "user_id",
            postgresql_where=text("workflow_id IS NOT NULL"),
        ),
        Index(
            "ix_llm_calls_workflow_execution_id_user_id",
            "workflow_execution_id",
            "user_id",
            postgresql_where=text("workflow_execution_id IS NOT NULL"),
        ),
        Index(
            "ix_llm_calls_backfill_key",
            "backfill_key",
            unique=True,
            postgresql_where=text("backfill_key IS NOT NULL"),
        ),
        Index("ix_llm_calls_created_at", "created_at"),
        Index(
            "ix_llm_calls_conversation_id_user_id_cause_seq",
            "conversation_id",
            "user_id",
            "cause_seq",
        ),
    )


class UsageSnapshotRow(Base):
    """A user's feature usage against their plan's limits, merged hourly."""

    __tablename__ = "usage_snapshots"
    timeline = NotRecorded("hourly counts; hitting a limit is why the work was refused")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    plan_type: Mapped[str] = mapped_column(Text, nullable=False)
    features: Mapped[list[dict[str, object]]] = mapped_column(
        jsonb(),
        nullable=False,
        server_default="[]",
        comment="FeatureUsage per feature and period; replaced whole on every hourly merge",
    )
    snapshot_date: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("plan_type", members(PlanType)),
        Index("ix_usage_snapshots_user_id_created_at", "user_id", "created_at"),
        Index("ix_usage_snapshots_user_id_snapshot_date", "user_id", "snapshot_date"),
        Index("ix_usage_snapshots_created_at", "created_at"),
    )
