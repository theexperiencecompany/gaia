"""The per-call LLM cost ledger and the hourly feature-usage snapshots."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.constants.chat import ConversationSource
from app.constants.llm import BackgroundCostChannel
from app.db.postgresql import Base
from app.db.tables.columns import (
    USERS_ID,
    created_at_column,
    literal_members,
    members,
    object_id,
    one_of,
    updated_at_column,
    user_id_column,
)
from app.models.llm_call_models import LLMCallDocument
from app.models.payment_models import PlanType


class LLMCallRow(Base):
    """One priced model call; counts, flags, timestamps and ids only, never prompt or completion text."""

    __tablename__ = "llm_calls"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_at: Mapped[datetime] = created_at_column()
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
    audio_seconds: Mapped[float] = mapped_column(
        Numeric(asdecimal=False), nullable=False, server_default="0"
    )
    # Exact in the database so a sum over a month never drifts; read back as a float.
    cost_usd: Mapped[float] = mapped_column(
        Numeric(asdecimal=False), nullable=False, server_default="0"
    )
    cost_source: Mapped[str] = mapped_column(Text, nullable=False)
    generation_id: Mapped[str | None] = mapped_column(Text)
    finish_reason: Mapped[str | None] = mapped_column(Text)
    error_family: Mapped[str | None] = mapped_column(Text)
    # No FKs on the run ids below: the ledger outlives deleted conversations and runs.
    conversation_id: Mapped[str | None] = mapped_column(Text)
    lane_thread: Mapped[str | None] = mapped_column(Text)
    root_request_id: Mapped[str | None] = mapped_column(Text)
    workflow_id: Mapped[str | None] = mapped_column(Text)
    workflow_execution_id: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[str | None] = mapped_column(Text)
    task_name: Mapped[str | None] = mapped_column(Text)
    cause_seq: Mapped[int | None] = mapped_column(Integer)
    channel: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    backfill_key: Mapped[str | None] = mapped_column(Text)
    backfilled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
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
        Index("ix_llm_calls_conversation_id_cause_seq", "conversation_id", "cause_seq"),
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
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("plan_type", members(PlanType)),
        Index("ix_usage_snapshots_user_id_created_at", "user_id", "created_at"),
        Index("ix_usage_snapshots_user_id_snapshot_date", "user_id", "snapshot_date"),
        Index("ix_usage_snapshots_created_at", "created_at"),
    )
