"""An account waiting to be erased, and the anonymous row that outlives it."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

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
from app.models.document_models import Document, OwnedDocument
from app.models.field_types import Int32, NonBlankStr
from app.models.payment_models import PlanType
from app.models.user_models import OnboardingNeed
from shared.py.analytics.catalog.onboarding import HeardFrom


class AccountDeletionDocument(OwnedDocument):
    """One account waiting to be erased.

    plan, ended_subscription and connected_apps are what the account had when it asked: asking
    ends the subscription and disconnects the apps, and both screens and summary come after.
    """

    requested_at: datetime
    erase_after: datetime
    surface: DeletionSurface
    plan: PlanType
    ended_subscription: bool
    connected_apps: list[str] = Field(default_factory=list)
    attempts: Int32 = 0


class AccountDeletionUpdate(BaseModel):
    """No field is settable by update: a row moves only through the repository's claim and settle writes."""

    model_config = ConfigDict(extra="forbid")


class DeletedAccountSummary(Document):
    """What is kept of an erased account: closed sets, ranges and months, and nothing that names anyone."""

    id: NonBlankStr
    joined_month: date
    left_month: date
    plan: PlanType
    ever_paid: bool
    months_subscribed: MonthsRange
    total_paid_range: PaidRange
    region: SummaryRegion
    profession: SummaryProfession
    heard_from: HeardFrom | None
    needs: list[OnboardingNeed]
    onboarding_completed: bool
    first_used_feature: SummaryFeature
    messages_range: CountRange
    active_days_range: CountRange
    workflows_range: CountRange
    reminders_range: CountRange
    briefs_range: CountRange
    surfaces: list[ConversationSource]
    connected_apps: list[str]
    features_used: list[SummaryFeature]
    usage_trend: UsageTrend
    hit_limit: bool
    contacted_support: bool
    ai_cost_range: AiCostRange


class DeletedAccountSummaryUpdate(BaseModel):
    """A summary is written once and never changed."""

    model_config = ConfigDict(extra="forbid")


class FeatureUse(BaseModel):
    """How often an account used one feature, and when it first did."""

    feature: SummaryFeature
    count: int
    first_at: datetime | None = None


class AccountUsage(BaseModel):
    """Everything the summary counts about one account, read from the tables its erasure empties."""

    features: list[FeatureUse]
    active_days: int
    recent_active_days: int
    earlier_active_days: int
    surfaces: list[ConversationSource]
    hit_limit: bool
    ai_cost_usd: float

    def count(self, feature: SummaryFeature) -> int:
        """Return how often the account used feature."""
        return next((use.count for use in self.features if use.feature is feature), 0)


class SharedAnswers(BaseModel):
    """How many live accounts give the same profession, timezone area and heard-from answer."""

    profession: int
    region: int
    heard_from: int
