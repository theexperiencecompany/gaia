"""Accounts waiting to be erased, and the anonymous rows that outlive them."""

import datetime as dt

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    func,
)
from sqlalchemy.orm import Mapped

from app.constants.account_deletion import (
    AiCostRange,
    CountRange,
    DeletionSurface,
    MonthsRange,
    PaidRange,
    SummaryFeature,
    SummaryProfession,
    SummaryRegion,
    UsageTrend,
)
from app.constants.chat import ConversationSource
from app.db.postgresql import Base
from app.db.tables.column_kinds import Reader, recorded_fact
from app.db.tables.columns import (
    USERS_ID,
    AwareDateTime,
    array_of,
    each_one_of,
    mapped_column,
    members,
    one_of,
    updated_at_column,
)
from app.models.payment_models import PlanType
from app.models.user_models import OnboardingNeed
from shared.py.analytics.catalog.onboarding import HeardFrom


def _month(column: str) -> CheckConstraint:
    """CHECK that a date column holds only the first of a month, so it never gives a day away."""
    return CheckConstraint(f"extract(day FROM {column}) = 1", name=f"{column}_first_day")


class AccountDeletionRow(Base):
    """An account its owner asked to delete: locked now, erased once erase_after passes. Restoring deletes the row."""

    __tablename__ = "account_deletions"

    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    requested_at: Mapped[dt.datetime] = mapped_column(AwareDateTime(), nullable=False)
    erase_after: Mapped[dt.datetime] = mapped_column(AwareDateTime(), nullable=False)
    surface: Mapped[str] = mapped_column(Text, nullable=False)
    plan: Mapped[str] = mapped_column(
        Text, nullable=False, comment="The plan when the account asked, which asking then ends"
    )
    ended_subscription: Mapped[bool] = mapped_column(
        Boolean, nullable=False, comment="Whether asking ends a subscription GAIA can cancel"
    )
    connected_apps: Mapped[list[str]] = mapped_column(
        array_of(Text),
        nullable=False,
        server_default="{}",
        comment="The apps connected when the account asked, which asking then disconnects",
    )
    attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        comment="Erase runs started; above 0 the account can no longer be restored",
    )
    run_after: Mapped[dt.datetime] = mapped_column(
        AwareDateTime(),
        nullable=False,
        server_default=func.now(),
        comment="When a run may next claim the account: a claim's lease, or the wait after a failure",
    )
    last_error: Mapped[str | None] = mapped_column(Text, **recorded_fact(Reader.OPERATOR_QUERIES))
    updated_at: Mapped[dt.datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id"),
        one_of("surface", members(DeletionSurface)),
        one_of("plan", members(PlanType)),
        Index("ix_account_deletions_erase_after", "erase_after"),
    )


class DeletedAccountSummaryRow(Base):
    """What is kept of an erased account: months, ranges and closed sets. No column may name or join to a person."""

    __tablename__ = "deleted_account_summaries"

    id: Mapped[str] = mapped_column(
        Text, primary_key=True, comment="Random: it holds no time and points at nothing"
    )
    joined_month: Mapped[dt.date] = mapped_column(
        Date, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    left_month: Mapped[dt.date] = mapped_column(
        Date, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    plan: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    ever_paid: Mapped[bool] = mapped_column(
        Boolean, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    months_subscribed: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    total_paid_range: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    region: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    profession: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    #: NULL when the account never said; somewhere_else when few accounts share the answer.
    heard_from: Mapped[str | None] = mapped_column(Text, **recorded_fact(Reader.OPERATOR_QUERIES))
    needs: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    onboarding_completed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    first_used_feature: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    messages_range: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    active_days_range: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    workflows_range: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    reminders_range: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    briefs_range: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    surfaces: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    #: Ids from GAIA's own app catalogue; an app the person added is stored as custom.
    connected_apps: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    features_used: Mapped[list[str]] = mapped_column(
        array_of(Text), nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    usage_trend: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    hit_limit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    contacted_support: Mapped[bool] = mapped_column(
        Boolean, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )
    ai_cost_range: Mapped[str] = mapped_column(
        Text, nullable=False, **recorded_fact(Reader.OPERATOR_QUERIES)
    )

    __table_args__ = (
        _month("joined_month"),
        _month("left_month"),
        one_of("plan", members(PlanType)),
        one_of("months_subscribed", members(MonthsRange)),
        one_of("total_paid_range", members(PaidRange)),
        one_of("region", members(SummaryRegion)),
        one_of("profession", members(SummaryProfession)),
        one_of("heard_from", members(HeardFrom)),
        each_one_of("needs", members(OnboardingNeed)),
        one_of("first_used_feature", members(SummaryFeature)),
        one_of("messages_range", members(CountRange)),
        one_of("active_days_range", members(CountRange)),
        one_of("workflows_range", members(CountRange)),
        one_of("reminders_range", members(CountRange)),
        one_of("briefs_range", members(CountRange)),
        each_one_of("surfaces", members(ConversationSource)),
        each_one_of("features_used", members(SummaryFeature)),
        one_of("usage_trend", members(UsageTrend)),
        one_of("ai_cost_range", members(AiCostRange)),
    )
