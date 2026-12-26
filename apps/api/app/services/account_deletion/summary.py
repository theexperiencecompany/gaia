"""Turn an account about to be erased into its anonymous row: months, ranges and closed sets.

An answer few people share would point at them, so a profession, timezone area or heard-from
answer is kept only while enough live accounts give the same one.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
import math
from typing import Final, TypeVar
from uuid import uuid4

from app.config.oauth_config import get_integration_by_id
from app.constants.account_deletion import (
    CUSTOM_APP,
    SUMMARY_MIN_SHARED,
    AiCostRange,
    CountRange,
    MonthsRange,
    PaidRange,
    SummaryFeature,
    SummaryProfession,
    SummaryRegion,
    UsageTrend,
)
from app.models.deleted_account_models import (
    AccountUsage,
    DeletedAccountSummary,
    SharedAnswers,
)
from app.models.payment_models import PaymentHistoryEntry, PlanType, Seller, SubscriptionDocument
from app.models.user_models import OnboardingPreferences, UserDocument
from shared.py.analytics.catalog.onboarding import HeardFrom

_R = TypeVar("_R", bound=StrEnum)

_DAYS_PER_MONTH: Final = 30.44
_USD: Final = "USD"
_CENTS: Final = 100
_PAID: Final = "succeeded"
#: Days with a message that must separate two windows before the trend is not steady.
_TREND_STEP: Final = 2

_COUNTS: Final = (
    (0, CountRange.NONE),
    (10, CountRange.UP_TO_10),
    (100, CountRange.UP_TO_100),
    (1000, CountRange.UP_TO_1000),
)
_MONTHS: Final = (
    (0, MonthsRange.NONE),
    (1, MonthsRange.ONE),
    (3, MonthsRange.UP_TO_3),
    (6, MonthsRange.UP_TO_6),
    (12, MonthsRange.UP_TO_12),
)
_DOLLARS_PAID: Final = (
    (0, PaidRange.NONE),
    (25, PaidRange.UP_TO_25),
    (100, PaidRange.UP_TO_100),
    (300, PaidRange.UP_TO_300),
)
_DOLLARS_SPENT: Final = (
    (0, AiCostRange.NONE),
    (1, AiCostRange.UP_TO_1),
    (10, AiCostRange.UP_TO_10),
    (50, AiCostRange.UP_TO_50),
)


@dataclass(frozen=True)
class LeavingAccount:
    """The account as it was when its owner asked to delete it."""

    user: UserDocument
    left_at: datetime
    plan: PlanType
    connected_apps: Sequence[str]
    contacted_support: bool


def _range(value: float, steps: Sequence[tuple[float, _R]], above: _R) -> _R:
    """Return the first step value fits under, or above when it is past them all."""
    return next((named for limit, named in steps if value <= limit), above)


def region_of(timezone: str | None) -> SummaryRegion:
    """Return the area a timezone names; one without an area (UTC) says nothing about where."""
    if not timezone:
        return SummaryRegion.OTHER
    area = timezone.partition("/")[0].lower()
    return SummaryRegion(area) if area in SummaryRegion else SummaryRegion.OTHER


def profession_of(profession: str | None) -> SummaryProfession:
    """Return the onboarding pick; words typed by hand are never kept."""
    if not profession:
        return SummaryProfession.UNANSWERED
    pick = profession.strip().lower()
    if pick in SummaryProfession and pick != SummaryProfession.UNANSWERED:
        return SummaryProfession(pick)
    return SummaryProfession.OTHER


def _month(moment: datetime) -> date:
    return moment.date().replace(day=1)


def _months_subscribed(subscriptions: Collection[SubscriptionDocument], left_at: datetime) -> int:
    """Count the months from each subscription's start to its end, a started month in full."""
    held = sum(
        (max((s.cancelled_at or left_at) - s.created_at, timedelta()) for s in subscriptions),
        timedelta(),
    )
    return math.ceil(held.total_seconds() / timedelta(days=_DAYS_PER_MONTH).total_seconds())


def _paid_range(payments: Collection[PaymentHistoryEntry]) -> PaidRange:
    if any(payment.currency.upper() != _USD for payment in payments):
        return PaidRange.OTHER_CURRENCY
    dollars = sum(payment.amount for payment in payments) / _CENTS
    return _range(dollars, _DOLLARS_PAID, PaidRange.OVER_300)


def _trend(usage: AccountUsage) -> UsageTrend:
    recent, earlier = usage.recent_active_days, usage.earlier_active_days
    if not recent and not earlier:
        return UsageTrend.QUIET
    if recent - earlier >= _TREND_STEP:
        return UsageTrend.GROWING
    if earlier - recent >= _TREND_STEP:
        return UsageTrend.DECLINING
    return UsageTrend.STEADY


def _first_used(usage: AccountUsage) -> SummaryFeature:
    used = [(use.first_at, use.feature) for use in usage.features if use.first_at is not None]
    return min(used)[1] if used else SummaryFeature.NONE


def _app_names(integration_ids: Collection[str]) -> list[str]:
    """Return the ids GAIA's catalogue knows; the name of an app the person added could name them."""
    return sorted(
        {
            integration_id if get_integration_by_id(integration_id) else CUSTOM_APP
            for integration_id in integration_ids
        }
    )


def _shared(answer: _R, sharing: int, other: _R) -> _R:
    return answer if sharing >= SUMMARY_MIN_SHARED else other


def summarise(
    leaving: LeavingAccount,
    usage: AccountUsage,
    shared: SharedAnswers,
    subscriptions: Collection[SubscriptionDocument],
    payments: Collection[PaymentHistoryEntry],
) -> DeletedAccountSummary:
    """Build the row kept of the account; its id is random, so it says nothing about who or when."""
    onboarding = leaving.user.onboarding
    answered = None if onboarding is None else onboarding.preferences
    preferences = answered or OnboardingPreferences()
    paid = [payment for payment in payments if payment.status == _PAID]
    # A test purchase cost nobody anything.
    real = [subscription for subscription in subscriptions if not subscription.is_test_purchase]
    through_apple = any(subscription.seller is Seller.APPLE for subscription in real)
    ever_paid = bool(paid) or through_apple
    profession = profession_of(preferences.profession)
    if profession is not SummaryProfession.UNANSWERED:
        profession = _shared(profession, shared.profession, SummaryProfession.OTHER)
    heard_from = preferences.heard_from
    if heard_from is not None:
        heard_from = _shared(heard_from, shared.heard_from, HeardFrom.SOMEWHERE_ELSE)
    return DeletedAccountSummary(
        id=uuid4().hex,
        joined_month=_month(leaving.user.created_at),
        left_month=_month(leaving.left_at),
        plan=leaving.plan,
        ever_paid=ever_paid,
        months_subscribed=_range(
            _months_subscribed(real, leaving.left_at) if ever_paid else 0,
            _MONTHS,
            MonthsRange.OVER_12,
        ),
        total_paid_range=PaidRange.THROUGH_APPLE if through_apple else _paid_range(paid),
        region=_shared(region_of(leaving.user.timezone), shared.region, SummaryRegion.OTHER),
        profession=profession,
        heard_from=heard_from,
        needs=preferences.needs or [],
        onboarding_completed=onboarding is not None and onboarding.completed,
        first_used_feature=_first_used(usage),
        messages_range=_range(usage.count(SummaryFeature.CHAT), _COUNTS, CountRange.OVER_1000),
        active_days_range=_range(usage.active_days, _COUNTS, CountRange.OVER_1000),
        workflows_range=_range(
            usage.count(SummaryFeature.WORKFLOWS), _COUNTS, CountRange.OVER_1000
        ),
        reminders_range=_range(
            usage.count(SummaryFeature.REMINDERS), _COUNTS, CountRange.OVER_1000
        ),
        briefs_range=_range(usage.count(SummaryFeature.BRIEFS), _COUNTS, CountRange.OVER_1000),
        surfaces=usage.surfaces,
        connected_apps=_app_names(leaving.connected_apps),
        features_used=[use.feature for use in usage.features if use.count],
        usage_trend=_trend(usage),
        hit_limit=usage.hit_limit,
        contacted_support=leaving.contacted_support,
        ai_cost_range=_range(usage.ai_cost_usd, _DOLLARS_SPENT, AiCostRange.OVER_50),
    )
