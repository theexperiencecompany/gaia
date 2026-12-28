"""Plans, subscriptions, checkout sessions and the webhook idempotency log."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    column,
    text,
)
from sqlalchemy.orm import Mapped

from app.constants.payments import CLAIMED_STATUS
from app.constants.timeline import PAYMENT_MAY_TAKE_SECONDS, Kind
from app.db.postgresql import Base
from app.db.tables.column_kinds import (
    IdIssuer,
    Reader,
    external_id,
    provider_vocabulary,
    recorded_fact,
)
from app.db.tables.columns import (
    USERS_ID,
    AwareDateTime,
    array_of,
    created_at_column,
    iso_currency,
    mapped_column,
    members,
    not_blank,
    object_id,
    one_of,
    updated_at_column,
    user_id_column,
)
from app.db.tables.timeline_reasons import PAYMENT_RESULTS
from app.db.timeline_rules import NotRecorded, Records, RecordsWork
from app.models.payment_models import PlanDuration, PlanTier, SubscriptionStatus
from app.models.webhook_models import WebhookProcessingStatus


class SubscriptionPlanRow(Base):
    """One catalogue plan, seeded by scripts/payment_setup.py and read-only in the app."""

    __tablename__ = "subscription_plans"
    timeline = NotRecorded("the catalogue, not about a user")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    dodo_product_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.DODO))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    plan_type: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(Text, nullable=False)
    duration: Mapped[str] = mapped_column(Text, nullable=False)
    max_users: Mapped[int | None] = mapped_column(Integer)
    features: Mapped[list[str]] = mapped_column(array_of(Text), nullable=False, server_default="{}")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        not_blank("dodo_product_id"),
        object_id(),
        iso_currency(),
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
    """A user's subscription, sold by Dodo or Apple, kept current by the billing writer."""

    __tablename__ = "subscriptions"
    timeline = Records(
        "plan",
        changes=[
            "status",
            "product_id",
            "next_product_id",
            "cancel_at_next_billing_date",
            "next_billing_date",
            "grace_until",
        ],
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    # Exactly one of the two is set, and says who sold it.
    dodo_subscription_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.DODO))
    apple_original_transaction_id: Mapped[str | None] = mapped_column(
        Text, **external_id(IdIssuer.APPLE)
    )
    user_id: Mapped[str] = user_id_column()
    # The Dodo customer this subscription bills, persisted for portal sessions.
    customer_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.DODO))
    product_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.SELLER))
    # What the next period is on, when a plan change waits for the renewal.
    next_product_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.SELLER))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    quantity: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str | None] = mapped_column(Text)
    payment_frequency_interval: Mapped[str | None] = mapped_column(
        Text, **provider_vocabulary(IdIssuer.DODO)
    )
    payment_frequency_count: Mapped[int | None] = mapped_column(Integer)
    subscription_period_interval: Mapped[str | None] = mapped_column(
        Text, **provider_vocabulary(IdIssuer.DODO)
    )
    subscription_period_count: Mapped[int | None] = mapped_column(Integer)
    recurring_pre_tax_amount: Mapped[int | None] = mapped_column(Integer)
    # What the buyer pays each period, tax included where the seller includes it.
    price_amount: Mapped[int | None] = mapped_column(Integer)
    cancel_at_next_billing_date: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    next_billing_date: Mapped[datetime | None] = mapped_column(AwareDateTime())
    previous_billing_date: Mapped[datetime | None] = mapped_column(AwareDateTime())
    cancelled_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    # A failed renewal keeps Pro until then.
    grace_until: Mapped[datetime | None] = mapped_column(AwareDateTime())
    # Bought in the seller's sandbox: it unlocks Pro and is no revenue.
    is_test_purchase: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    last_event_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    discount_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.DODO))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        iso_currency(),
        one_of("status", members(SubscriptionStatus)),
        UniqueConstraint("dodo_subscription_id"),
        UniqueConstraint("apple_original_transaction_id"),
        CheckConstraint(
            "num_nonnulls(dodo_subscription_id, apple_original_transaction_id) = 1",
            name="one_seller",
        ),
        not_blank("dodo_subscription_id"),
        not_blank("apple_original_transaction_id"),
        Index("ix_subscriptions_user_id_status", "user_id", "status"),
        Index("ix_subscriptions_user_id_created_at", "user_id", "created_at"),
        Index("ix_subscriptions_status", "status"),
    )


class CheckoutSessionRow(Base):
    """A Dodo checkout session, read when the redirect beats the activation webhook."""

    __tablename__ = "checkout_sessions"
    timeline = Records("checkout", changes=["product_id"])

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    session_id: Mapped[str] = mapped_column(Text, nullable=False, **external_id(IdIssuer.DODO))
    product_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.DODO))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        UniqueConstraint("session_id"),
        Index("ix_checkout_sessions_user_id_created_at", "user_id", "created_at"),
    )


class ProcessedWebhookRow(Base):
    """One webhook delivery's claim and outcome, so a redelivery is handled once."""

    __tablename__ = "processed_webhooks"
    timeline = RecordsWork(
        Kind.PAYMENT_RECEIVED,
        key=["webhook_id"],
        on="payment_id",
        name="event_type",
        state=["status"],
        results=PAYMENT_RESULTS,
        error="error_code",
        started="occurred_at",
        may_take_seconds=PAYMENT_MAY_TAKE_SECONDS,
        details=["amount_minor", "currency", "error_code"],
    )

    webhook_id: Mapped[str] = mapped_column(Text, nullable=False)
    event_type: Mapped[str] = mapped_column(
        Text, nullable=False, **provider_vocabulary(IdIssuer.SELLER)
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str | None] = mapped_column(Text)
    payment_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.SELLER))
    subscription_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.SELLER))
    processed_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    # SET NULL, not CASCADE: the idempotency claim must outlive the account it billed.
    user_id: Mapped[str | None] = mapped_column(Text, ForeignKey(USERS_ID, ondelete="SET NULL"))
    amount_minor: Mapped[int | None] = mapped_column(
        BigInteger, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    currency: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("webhook_id"),
        iso_currency(),
        one_of("status", [CLAIMED_STATUS, *members(WebhookProcessingStatus)]),
        Index("ix_processed_webhooks_user_id_occurred_at", "user_id", text("occurred_at DESC")),
        Index("ix_processed_webhooks_processed_at", "processed_at"),
        Index(
            "ix_processed_webhooks_processed_at_claimed",
            "processed_at",
            postgresql_where=column("status") == CLAIMED_STATUS,
        ),
    )
