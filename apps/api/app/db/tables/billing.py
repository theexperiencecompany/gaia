"""Plans, subscriptions, checkout sessions and the webhook idempotency log."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.constants.payments import CLAIMED_STATUS
from app.db.postgresql import Base
from app.db.tables.columns import members, object_id, one_of, updated_at_column, user_id_column
from app.models.payment_models import PlanDuration, PlanTier, SubscriptionStatus


class SubscriptionPlanRow(Base):
    """One catalogue plan, seeded by scripts/payment_setup.py and read-only in the app."""

    __tablename__ = "subscription_plans"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    dodo_product_id: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    plan_type: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    duration: Mapped[str] = mapped_column(Text, nullable=False)
    max_users: Mapped[int | None] = mapped_column(Integer)
    features: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("plan_type", members(PlanTier)),
        one_of("duration", members(PlanDuration)),
        Index("ix_subscription_plans_is_active_amount", "is_active", "amount"),
        Index("ix_subscription_plans_name_duration", "name", "duration"),
        Index(
            "ix_subscription_plans_dodo_product_id",
            "dodo_product_id",
            postgresql_where=text("dodo_product_id IS NOT NULL"),
        ),
    )


class SubscriptionRow(Base):
    """A user's Dodo subscription, kept current by the webhook reducer."""

    __tablename__ = "subscriptions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    dodo_subscription_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    product_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    quantity: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str | None] = mapped_column(Text)
    payment_frequency_interval: Mapped[str | None] = mapped_column(Text)
    payment_frequency_count: Mapped[int | None] = mapped_column(Integer)
    subscription_period_interval: Mapped[str | None] = mapped_column(Text)
    subscription_period_count: Mapped[int | None] = mapped_column(Integer)
    recurring_pre_tax_amount: Mapped[int | None] = mapped_column(Integer)
    cancel_at_next_billing_date: Mapped[bool | None] = mapped_column(Boolean)
    # Dodo's ISO strings, stored verbatim as the model declares them.
    next_billing_date: Mapped[str | None] = mapped_column(Text)
    previous_billing_date: Mapped[str | None] = mapped_column(Text)
    cancelled_at: Mapped[str | None] = mapped_column(Text)
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_: Mapped[dict[str, object] | None] = mapped_column(
        "metadata",
        JSONB,
        comment="Dodo's checkout metadata as sent, written once at activation and never read",
    )
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("status", members(SubscriptionStatus)),
        UniqueConstraint("dodo_subscription_id"),
        Index("ix_subscriptions_user_id_status", "user_id", "status"),
        Index("ix_subscriptions_user_id_created_at", "user_id", "created_at"),
        Index("ix_subscriptions_product_id", "product_id"),
        Index("ix_subscriptions_status", "status"),
    )


class CheckoutSessionRow(Base):
    """A Dodo checkout session, read when the redirect beats the activation webhook."""

    __tablename__ = "checkout_sessions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    session_id: Mapped[str] = mapped_column(Text, nullable=False)
    product_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        UniqueConstraint("session_id"),
        Index("ix_checkout_sessions_user_id_created_at", "user_id", "created_at"),
    )


class ProcessedWebhookRow(Base):
    """One webhook delivery's claim and outcome, so a redelivery is handled once."""

    __tablename__ = "processed_webhooks"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    webhook_id: Mapped[str] = mapped_column(Text, nullable=False)
    event_type: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str | None] = mapped_column(Text)
    payment_id: Mapped[str | None] = mapped_column(Text)
    subscription_id: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        UniqueConstraint("webhook_id"),
        Index("ix_processed_webhooks_processed_at", "processed_at"),
        Index(
            "ix_processed_webhooks_processed_at_claimed",
            "processed_at",
            postgresql_where=text(f"status = '{CLAIMED_STATUS}'"),
        ),
    )
