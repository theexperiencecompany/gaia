"""The anonymous row: ranges at their edges, months only, and no answer few people share."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from app.constants.account_deletion import (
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
from app.constants.chat import ConversationSource
from app.models.deleted_account_models import (
    AccountUsage,
    DeletedAccountSummary,
    FeatureUse,
    SharedAnswers,
)
from app.models.payment_models import (
    PaymentHistoryEntry,
    PlanType,
    SubscriptionDocument,
    SubscriptionStatus,
)
from app.models.user_models import (
    OnboardingNeed,
    OnboardingPreferences,
    OnboardingSubdocument,
    UserDocument,
)
from app.services.account_deletion.summary import (
    LeavingAccount,
    profession_of,
    region_of,
    summarise,
)
from shared.py.analytics.catalog.onboarding import HeardFrom

LEFT = datetime(2026, 11, 19, 22, 45, tzinfo=UTC)
CROWD = SharedAnswers(profession=50, region=50, heard_from=50)

pytestmark = pytest.mark.unit


def _usage(**overrides: object) -> AccountUsage:
    quiet: dict[str, object] = {
        "features": [],
        "active_days": 0,
        "recent_active_days": 0,
        "earlier_active_days": 0,
        "surfaces": [],
        "hit_limit": False,
        "ai_cost_usd": 0.0,
    }
    return AccountUsage.model_validate({**quiet, **overrides})


def _user(**preferences: object) -> UserDocument:
    return UserDocument(
        id="507f1f77bcf86cd799439011",
        email="mira@example.com",
        name="Mira",
        timezone="Asia/Kolkata",
        created_at=datetime(2026, 3, 27, 11, tzinfo=UTC),
        onboarding=OnboardingSubdocument(
            completed=True, preferences=OnboardingPreferences.model_validate(preferences)
        ),
    )


def _subscription(started: datetime, cancelled: datetime | None) -> SubscriptionDocument:
    return SubscriptionDocument(
        dodo_subscription_id="sub_1",
        user_id="507f1f77bcf86cd799439011",
        product_id="p",
        status=SubscriptionStatus.CANCELLED,
        created_at=started,
        cancelled_at=cancelled,
    )


def _payment(cents: int, currency: str = "USD", status: str = "succeeded") -> PaymentHistoryEntry:
    return PaymentHistoryEntry(
        payment_id="pay", status=status, amount=cents, currency=currency, created_at=LEFT
    )


def _summary(
    *,
    user: UserDocument | None = None,
    usage: AccountUsage | None = None,
    shared: SharedAnswers = CROWD,
    subscriptions: list[SubscriptionDocument] | None = None,
    payments: list[PaymentHistoryEntry] | None = None,
    apps: tuple[str, ...] = (),
) -> DeletedAccountSummary:
    return summarise(
        LeavingAccount(user or _user(), LEFT, PlanType.PRO, apps, contacted_support=False),
        usage or _usage(),
        shared,
        subscriptions or [],
        payments or [],
    )


def test_dates_are_months_and_nothing_names_the_person() -> None:
    summary = _summary(user=_user(profession="founder", other_need="my startup Zephyr"))

    assert (summary.joined_month, summary.left_month) == (date(2026, 3, 1), date(2026, 11, 1))
    written = summary.model_dump_json()
    for secret in ("mira", "Mira", "507f1f77", "Zephyr", "Kolkata", "19"):
        assert secret not in written.replace(summary.id, "")


def test_two_rows_of_one_account_share_no_id() -> None:
    assert _summary().id != _summary().id


@pytest.mark.parametrize(
    ("timezone", "region"),
    [
        ("Asia/Kolkata", SummaryRegion.ASIA),
        ("America/Argentina/Buenos_Aires", SummaryRegion.AMERICA),
        ("UTC", SummaryRegion.OTHER),
        (None, SummaryRegion.OTHER),
        ("Etc/GMT+5", SummaryRegion.OTHER),
    ],
)
def test_a_timezone_gives_its_area_and_never_its_city(
    timezone: str | None, region: SummaryRegion
) -> None:
    assert region_of(timezone) is region


@pytest.mark.parametrize(
    ("typed", "kept"),
    [
        ("Founder", SummaryProfession.FOUNDER),
        ("I run Zephyr Labs", SummaryProfession.OTHER),
        ("unanswered", SummaryProfession.OTHER),
        (None, SummaryProfession.UNANSWERED),
    ],
)
def test_only_an_offered_profession_is_kept(typed: str | None, kept: SummaryProfession) -> None:
    assert profession_of(typed) is kept


def test_an_answer_too_few_share_is_stored_as_other() -> None:
    user = _user(profession="student", heard_from="podcast", needs=["inbox"])
    enough, few = SUMMARY_MIN_SHARED, SUMMARY_MIN_SHARED - 1

    named = _summary(
        user=user, shared=SharedAnswers(profession=enough, region=enough, heard_from=enough)
    )
    hidden = _summary(user=user, shared=SharedAnswers(profession=few, region=few, heard_from=few))

    assert (named.profession, named.region, named.heard_from) == (
        SummaryProfession.STUDENT,
        SummaryRegion.ASIA,
        HeardFrom.PODCAST,
    )
    assert (hidden.profession, hidden.region, hidden.heard_from) == (
        SummaryProfession.OTHER,
        SummaryRegion.OTHER,
        HeardFrom.SOMEWHERE_ELSE,
    )
    assert hidden.needs == [OnboardingNeed.INBOX]


def test_a_question_never_answered_stays_unanswered_however_few() -> None:
    nobody = SharedAnswers(profession=0, region=0, heard_from=0)
    summary = _summary(user=_user(), shared=nobody)
    assert (summary.profession, summary.heard_from) == (SummaryProfession.UNANSWERED, None)


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, "0"),
        (1, "1-10"),
        (10, "1-10"),
        (11, "11-100"),
        (100, "11-100"),
        (1000, "101-1000"),
        (1001, "1000+"),
    ],
)
def test_each_count_falls_in_its_own_range(count: int, expected: str) -> None:
    counted = {
        SummaryFeature.CHAT: "messages_range",
        SummaryFeature.WORKFLOWS: "workflows_range",
        SummaryFeature.REMINDERS: "reminders_range",
        SummaryFeature.BRIEFS: "briefs_range",
    }
    for feature, column in counted.items():
        summary = _summary(usage=_usage(features=[FeatureUse(feature=feature, count=count)]))
        ranges = {named: getattr(summary, named) for named in counted.values()}
        assert ranges == {**dict.fromkeys(ranges, CountRange.NONE), column: CountRange(expected)}
    assert _summary(usage=_usage(active_days=count)).active_days_range is CountRange(expected)


@pytest.mark.parametrize(
    ("days", "cancelled_after", "expected"),
    [
        (31, None, MonthsRange.UP_TO_3),
        (30, None, MonthsRange.ONE),
        (400, None, MonthsRange.OVER_12),
        (400, 60, MonthsRange.UP_TO_3),
    ],
)
def test_months_run_to_the_cancellation_or_to_leaving(
    days: int, cancelled_after: int | None, expected: MonthsRange
) -> None:
    started = LEFT - timedelta(days=days)
    cancelled = None if cancelled_after is None else started + timedelta(days=cancelled_after)
    summary = _summary(payments=[_payment(100)], subscriptions=[_subscription(started, cancelled)])
    assert summary.months_subscribed is expected


@pytest.mark.parametrize(
    ("cents", "expected"), [(30000, PaidRange.UP_TO_300), (30001, PaidRange.OVER_300)]
)
def test_money_paid_falls_in_its_range(cents: int, expected: PaidRange) -> None:
    assert _summary(payments=[_payment(cents)]).total_paid_range is expected


def test_onboarding_is_completed_only_when_it_was() -> None:
    halfway = _user().model_copy(update={"onboarding": OnboardingSubdocument(completed=False)})
    never = _user().model_copy(update={"onboarding": None})
    finished = [_summary(user=user).onboarding_completed for user in (_user(), halfway, never)]
    assert finished == [True, False, False]


@pytest.mark.parametrize(
    ("dollars", "expected"),
    [
        (0, AiCostRange.NONE),
        (0.4, AiCostRange.UP_TO_1),
        (10, AiCostRange.UP_TO_10),
        (51, AiCostRange.OVER_50),
    ],
)
def test_ai_cost_falls_in_its_range(dollars: float, expected: AiCostRange) -> None:
    assert _summary(usage=_usage(ai_cost_usd=dollars)).ai_cost_range is expected


def test_only_payments_that_went_through_count() -> None:
    subscription = _subscription(LEFT - timedelta(days=70), LEFT)

    paid = _summary(
        payments=[_payment(2000), _payment(9000, status="failed")], subscriptions=[subscription]
    )
    never = _summary(payments=[_payment(2000, status="failed")], subscriptions=[subscription])

    assert (paid.ever_paid, paid.total_paid_range, paid.months_subscribed) == (
        True,
        PaidRange.UP_TO_25,
        MonthsRange.UP_TO_3,
    )
    assert (never.ever_paid, never.total_paid_range, never.months_subscribed) == (
        False,
        PaidRange.NONE,
        MonthsRange.NONE,
    )


@pytest.mark.parametrize(
    ("is_test", "expected"),
    [
        (False, (True, PaidRange.THROUGH_APPLE, MonthsRange.UP_TO_3)),
        (True, (False, PaidRange.NONE, MonthsRange.NONE)),
    ],
)
def test_someone_who_paid_apple_has_paid_and_a_test_purchase_has_not(
    is_test: bool, expected: tuple[bool, PaidRange, MonthsRange]
) -> None:
    apple = SubscriptionDocument(
        apple_original_transaction_id="2000000001",
        user_id="507f1f77bcf86cd799439011",
        status=SubscriptionStatus.ACTIVE,
        created_at=LEFT - timedelta(days=70),
        is_test_purchase=is_test,
    )
    summary = _summary(subscriptions=[apple])
    assert (summary.ever_paid, summary.total_paid_range, summary.months_subscribed) == expected


def test_money_in_another_currency_is_not_added_up_as_dollars() -> None:
    assert _summary(payments=[_payment(99900, "INR")]).total_paid_range is PaidRange.OTHER_CURRENCY


@pytest.mark.parametrize(
    ("recent", "earlier", "trend"),
    [
        (0, 0, UsageTrend.QUIET),
        (5, 3, UsageTrend.GROWING),
        (4, 3, UsageTrend.STEADY),
        (3, 5, UsageTrend.DECLINING),
        (1, 0, UsageTrend.STEADY),
        (0, 1, UsageTrend.STEADY),
    ],
)
def test_the_trend_compares_two_fortnights(recent: int, earlier: int, trend: UsageTrend) -> None:
    usage = _usage(recent_active_days=recent, earlier_active_days=earlier)
    assert _summary(usage=usage).usage_trend is trend


def test_the_first_feature_is_the_earliest_used_and_unused_ones_are_left_out() -> None:
    summary = _summary(
        usage=_usage(
            features=[
                FeatureUse(feature=SummaryFeature.CHAT, count=3, first_at=LEFT),
                FeatureUse(
                    feature=SummaryFeature.TODOS, count=1, first_at=LEFT - timedelta(days=1)
                ),
                FeatureUse(feature=SummaryFeature.NOTES, count=0),
            ],
            surfaces=[ConversationSource.WEB],
        )
    )
    assert summary.first_used_feature is SummaryFeature.TODOS
    assert summary.features_used == [SummaryFeature.CHAT, SummaryFeature.TODOS]
    assert _summary().first_used_feature is SummaryFeature.NONE


def test_an_app_the_person_added_is_never_named() -> None:
    summary = _summary(apps=("gmail", "custom_mira_crm", "custom_mira_wiki"))
    assert summary.connected_apps == ["custom", "gmail"]
