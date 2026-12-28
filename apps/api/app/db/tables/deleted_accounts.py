"""The anonymous rows that outlive erased accounts."""

import datetime as dt

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    Text,
)
from sqlalchemy.orm import Mapped

from app.constants.account_deletion import (
    AiCostRange,
    CountRange,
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
    array_of,
    each_one_of,
    mapped_column,
    members,
    one_of,
)
from app.db.timeline_rules import NotRecorded
from app.models.payment_models import PlanType
from app.models.user_models import OnboardingNeed
from shared.py.analytics.catalog.onboarding import HeardFrom


class DeletedAccountSummaryRow(Base):
    """What is kept of an erased account: months, ranges and closed sets. No column may name or join to a person."""

    __tablename__ = "deleted_account_summaries"
    timeline = NotRecorded("kept without naming anyone")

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
        # Only the first of a month, so a date never gives the day away.
        CheckConstraint("extract(day FROM joined_month) = 1", name="joined_month_first_day"),
        CheckConstraint("extract(day FROM left_month) = 1", name="left_month_first_day"),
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
