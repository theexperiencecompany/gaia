"""The per-call LLM cost ledger, its per-user daily rollup and the hourly feature-usage snapshots."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base
from app.db.repositories.llm_calls import LLMCallDocument
from app.db.tables.columns import (
    USERS_ID,
    literal_members,
    members,
    object_id,
    one_of,
    updated_at_column,
    user_id_column,
)
from app.models.payment_models import PlanType


class LLMCallRow(Base):
    """One priced model call; counts, flags, timestamps and ids only, never prompt or completion text."""

    __tablename__ = "llm_calls"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    user_id: Mapped[str | None] = mapped_column(Text, ForeignKey(USERS_ID, ondelete="CASCADE"))
    agent_name: Mapped[str] = mapped_column(Text, nullable=False)
    background: Mapped[bool] = mapped_column(Boolean, nullable=False)
    charge_to_budget: Mapped[bool] = mapped_column(Boolean, nullable=False)
    model_requested: Mapped[str] = mapped_column(Text, nullable=False)
    model_served: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cached_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    reasoning_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    audio_seconds: Mapped[float] = mapped_column(Double, nullable=False, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Double, nullable=False, server_default="0")
    cost_source: Mapped[str] = mapped_column(Text, nullable=False)
    generation_id: Mapped[str | None] = mapped_column(Text)
    finish_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="ok")
    error_family: Mapped[str | None] = mapped_column(Text)
    # No FKs on the run ids below: the ledger outlives deleted conversations and runs.
    conversation_id: Mapped[str | None] = mapped_column(Text)
    lane_thread: Mapped[str | None] = mapped_column(Text)
    root_request_id: Mapped[str | None] = mapped_column(Text)
    workflow_id: Mapped[str | None] = mapped_column(Text)
    workflow_execution_id: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[str | None] = mapped_column(Text)
    task_name: Mapped[str | None] = mapped_column(Text)
    channel: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[float | None] = mapped_column(Double)
    backfill_key: Mapped[str | None] = mapped_column(Text)
    backfilled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("cost_source", literal_members(LLMCallDocument, "cost_source")),
        one_of("status", literal_members(LLMCallDocument, "status")),
        one_of("error_family", literal_members(LLMCallDocument, "error_family")),
        CheckConstraint("error_family IS NULL OR status = 'error'", name="error_family_on_error"),
        Index("ix_llm_calls_user_id_created_at", "user_id", "created_at"),
        Index("ix_llm_calls_conversation_id_created_at", "conversation_id", "created_at"),
        Index("ix_llm_calls_agent_name_created_at", "agent_name", "created_at"),
        Index(
            "ix_llm_calls_workflow_execution_id",
            "workflow_execution_id",
            postgresql_where=text("workflow_execution_id IS NOT NULL"),
        ),
        Index(
            "ix_llm_calls_backfill_key",
            "backfill_key",
            unique=True,
            postgresql_where=text("backfill_key IS NOT NULL"),
        ),
        Index("ix_llm_calls_created_at", "created_at"),
    )


class UsageDailyRow(Base):
    """One user's LLM spend and token rollup for one UTC day."""

    __tablename__ = "usage_daily"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    date: Mapped[str] = mapped_column(Text, nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost: Mapped[float] = mapped_column(Double, nullable=False, server_default="0")
    aux_cost: Mapped[float] = mapped_column(Double, nullable=False, server_default="0")
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    cached_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    reasoning_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    aux_input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    aux_output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    aux_cached_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    aux_reasoning_tokens: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default="0"
    )
    cost_actual: Mapped[float | None] = mapped_column(Double)
    aux_cost_actual: Mapped[float | None] = mapped_column(Double)
    cost_actual_coverage: Mapped[float | None] = mapped_column(Double)
    cost_actual_provider_mix: Mapped[dict[str, float] | None] = mapped_column(
        JSONB,
        comment="Provider name to its share of the day's billed cost, written whole by the true-cost backfill",
    )
    cost_actual_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        CheckConstraint(
            "(cost_actual IS NULL) = (aux_cost_actual IS NULL)"
            " AND (cost_actual IS NULL) = (cost_actual_coverage IS NULL)"
            " AND (cost_actual IS NULL) = (cost_actual_provider_mix IS NULL)"
            " AND (cost_actual IS NULL) = (cost_actual_at IS NULL)",
            name="cost_actual_whole",
        ),
        UniqueConstraint("user_id", "date"),
        Index("ix_usage_daily_date", "date"),
    )


class UsageSnapshotRow(Base):
    """A user's feature usage against their plan's limits, merged hourly."""

    __tablename__ = "usage_snapshots"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    plan_type: Mapped[str] = mapped_column(Text, nullable=False)
    features: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="[]",
        comment="FeatureUsage per feature and period; replaced whole on every hourly merge",
    )
    snapshot_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("plan_type", members(PlanType)),
        Index("ix_usage_snapshots_user_id_created_at", "user_id", "created_at"),
        Index("ix_usage_snapshots_user_id_snapshot_date", "user_id", "snapshot_date"),
        Index("ix_usage_snapshots_plan_type", "plan_type"),
        Index("ix_usage_snapshots_created_at", "created_at"),
    )
