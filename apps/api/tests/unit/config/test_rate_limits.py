"""Unit tests for rate limiting configuration.

Tests cover:
- RateLimitPeriod enum values
- RateLimitConfig defaults and custom values
- FeatureInfo model
- TieredRateLimits model with defaults
- FEATURE_LIMITS dictionary completeness and structure
- get_feature_limits: known and unknown feature keys
- get_limits_for_plan: free vs pro plan retrieval
- get_reset_time: daily and monthly boundary calculations
- get_time_window_key: daily and monthly key formats
- get_feature_info: known and unknown features
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import ClassVar, cast
from unittest.mock import patch

import pytest

from app.config.rate_limits import (
    CONNECTOR_CONCURRENT_RUNNERS,
    FEATURE_LIMITS,
    FeatureInfo,
    RateLimitConfig,
    RateLimitPeriod,
    TieredRateLimits,
    billing_month_window,
    connector_concurrent_runners,
    derive_pro_benefits,
    get_feature_info,
    get_feature_limits,
    get_limits_for_plan,
    get_reset_time,
    get_time_window_key,
)
from app.models.payment_models import PlanType
from tests.helpers import effective_limit

# ---------------------------------------------------------------------------
# Tests: RateLimitPeriod
# ---------------------------------------------------------------------------


class TestRateLimitPeriod:
    """Tests for the RateLimitPeriod enum."""

    def test_day_value(self) -> None:
        assert RateLimitPeriod.DAY == "day"
        assert RateLimitPeriod.DAY.value == "day"

    def test_month_value(self) -> None:
        assert RateLimitPeriod.MONTH == "month"
        assert RateLimitPeriod.MONTH.value == "month"

    def test_is_string_enum(self) -> None:
        assert isinstance(RateLimitPeriod.DAY, str)
        assert isinstance(RateLimitPeriod.MONTH, str)

    def test_only_two_members(self) -> None:
        assert len(RateLimitPeriod) == 2


# ---------------------------------------------------------------------------
# Tests: RateLimitConfig
# ---------------------------------------------------------------------------


class TestRateLimitConfig:
    """Tests for the RateLimitConfig model."""

    def test_defaults_are_zero(self) -> None:
        config = RateLimitConfig()
        assert config.day == 0
        assert config.month == 0

    def test_custom_values(self) -> None:
        config = RateLimitConfig(day=100, month=3000)
        assert config.day == 100
        assert config.month == 3000

    def test_partial_override(self) -> None:
        config = RateLimitConfig(day=50)
        assert config.day == 50
        assert config.month == 0

    def test_is_pydantic_model(self) -> None:
        config = RateLimitConfig(day=1, month=2)
        data = config.model_dump()
        assert data == {"day": 1, "month": 2}


# ---------------------------------------------------------------------------
# Tests: FeatureInfo
# ---------------------------------------------------------------------------


class TestFeatureInfo:
    """Tests for the FeatureInfo model."""

    def test_construction(self) -> None:
        info = FeatureInfo(title="Test Feature", description="A test feature.")
        assert info.title == "Test Feature"
        assert info.description == "A test feature."

    def test_serialization(self) -> None:
        info = FeatureInfo(title="T", description="D")
        data = info.model_dump()
        assert data == {"title": "T", "description": "D"}


# ---------------------------------------------------------------------------
# Tests: TieredRateLimits
# ---------------------------------------------------------------------------


class TestTieredRateLimits:
    """Tests for the TieredRateLimits model."""

    def test_defaults_are_zero_configs(self) -> None:
        limits = TieredRateLimits(
            info=FeatureInfo(title="Test", description="Test feature"),
        )
        assert limits.free.day == 0
        assert limits.free.month == 0
        assert limits.pro.day == 0
        assert limits.pro.month == 0

    def test_custom_free_and_pro(self) -> None:
        limits = TieredRateLimits(
            free=RateLimitConfig(day=10, month=100),
            pro=RateLimitConfig(day=100, month=1000),
            info=FeatureInfo(title="Feature", description="Desc"),
        )
        assert limits.free.day == 10
        assert limits.free.month == 100
        assert limits.pro.day == 100
        assert limits.pro.month == 1000

    def test_info_is_required(self) -> None:
        with pytest.raises(Exception):
            TieredRateLimits()  # type: ignore[call-arg]  # bare construction exercises required-arg validation


# ---------------------------------------------------------------------------
# Tests: FEATURE_LIMITS dictionary
# ---------------------------------------------------------------------------


class TestFeatureLimits:
    """Tests for the FEATURE_LIMITS configuration dictionary."""

    # All feature keys that should be present (keep in sync with FEATURE_LIMITS in rate_limits.py)
    EXPECTED_FEATURES: ClassVar[list[str]] = [
        "chat_messages",
        "voice_mode",
        "file_upload",
        "file_analysis",
        "audio_transcription",
        "session_files",
        "skill_operations",
        "generate_image",
        "deep_research",
        "document_generation",
        "onboarding_generation",
        "platform_link_code",
        "web_search",
        "webpage_fetch",
        "download",
        "workflow_operations",
        "trigger_workflow_executions",
        "trigger_todo_executions",
        "todo_operations",
        "calendar_management",
        "reminder_operations",
        "mail_actions",
        "notes",
        "memory",
        "sandbox_creation",
        "bash_execution",
        "connector_calls",
        "connector_runner_seconds",
        "define_connector",
        "workspace_read",
        "workspace_write",
        "workspace_edit",
        "workspace_query_json",
        "workspace_grep",
        "flowchart_creation",
        "artifact_creation",
        "weather_checks",
        "notification_operations",
        "integration_publish",
        "integration_clone",
        "imessage_registration",
        "browser_task",
        "account_platform_connect",
    ]

    def test_all_expected_features_present(self) -> None:
        for feature in self.EXPECTED_FEATURES:
            assert feature in FEATURE_LIMITS, f"Missing feature: {feature}"

    def test_no_unexpected_features(self) -> None:
        for feature in FEATURE_LIMITS:
            assert feature in self.EXPECTED_FEATURES, f"Unexpected feature: {feature}"

    def test_imessage_registration_is_pro_gated_and_small(self) -> None:
        """The iMessage connect throttle: no free access, and a tight paid cap."""
        limits = FEATURE_LIMITS["imessage_registration"]
        assert limits.free.day == 0
        assert limits.free.month == 0
        assert 0 < limits.pro.day <= 20

    def test_all_features_have_valid_structure(self) -> None:
        for key, limits in FEATURE_LIMITS.items():
            assert isinstance(limits, TieredRateLimits), f"{key} is not TieredRateLimits"
            assert isinstance(limits.free, RateLimitConfig), f"{key}.free is not RateLimitConfig"
            assert isinstance(limits.pro, RateLimitConfig), f"{key}.pro is not RateLimitConfig"
            assert isinstance(limits.info, FeatureInfo), f"{key}.info is not FeatureInfo"

    def test_pro_limits_gte_free_limits(self) -> None:
        """Pro is never more restrictive than Free (0 = unlimited when the tier has access)."""
        for key, limits in FEATURE_LIMITS.items():
            for period in ("day", "month"):
                free = effective_limit(limits.free, period)
                pro = effective_limit(limits.pro, period)
                assert pro >= free, f"{key}: pro {period} ({pro}) < free {period} ({free})"

    def test_monthly_limits_gte_daily_limits(self) -> None:
        """Monthly limits should be >= daily limits for both tiers."""
        for key, limits in FEATURE_LIMITS.items():
            assert limits.free.month >= limits.free.day, (
                f"{key}: free month ({limits.free.month}) < free day ({limits.free.day})"
            )
            assert limits.pro.month >= limits.pro.day, (
                f"{key}: pro month ({limits.pro.month}) < pro day ({limits.pro.day})"
            )

    def test_all_features_have_nonempty_info(self) -> None:
        for key, limits in FEATURE_LIMITS.items():
            assert limits.info.title, f"{key} has empty title"
            assert limits.info.description, f"{key} has empty description"

    # Features intentionally restricted to paid-only (free limits are 0).
    PAID_ONLY_FEATURES: ClassVar[set[str]] = {
        "voice_mode",
        "imessage_registration",
        "onboarding_generation",
        "artifact_creation",
    }

    # Cost-walled features: no daily message-count wall on free (free.day == 0)
    # because the rolling daily COST budget is the real wall. The monthly count
    # survives only as an extreme abuse backstop.
    COST_WALLED_FEATURES: ClassVar[set[str]] = {"chat_messages"}

    def test_free_limits_are_positive(self) -> None:
        """Non-paid-only features should have at least some free tier allowance."""
        for key, limits in FEATURE_LIMITS.items():
            if key in self.PAID_ONLY_FEATURES:
                # Paid-only features deliberately have free.day == free.month == 0
                assert limits.free.day == 0, f"{key}: expected free day == 0 (paid-only)"
                assert limits.free.month == 0, f"{key}: expected free month == 0 (paid-only)"
            elif key in self.COST_WALLED_FEATURES:
                # Daily count wall removed — the cost budget gates daily use.
                # Month stays as an abuse backstop, so free.month must be set.
                assert limits.free.day == 0, f"{key}: expected free day == 0 (cost-walled)"
                assert limits.free.month > 0, f"{key}: expected free month backstop"
            else:
                assert limits.free.day > 0, f"{key}: free day is 0"
                assert limits.free.month > 0, f"{key}: free month is 0"

    def test_specific_chat_messages_limits(self) -> None:
        chat = FEATURE_LIMITS["chat_messages"]
        # No daily message-count wall on free — the rolling cost budget is the
        # wall; the monthly count is only an extreme abuse backstop.
        assert chat.free.day == 0
        assert chat.free.month == 2000
        # Pro also has no daily message count (0 = uncapped); only the monthly
        # abuse backstop.
        assert chat.pro.day == 0
        assert chat.pro.month == 60000

    def test_specific_generate_image_limits(self) -> None:
        img = FEATURE_LIMITS["generate_image"]
        assert img.free.day == 1
        assert img.free.month == 2
        assert img.pro.day == 45
        assert img.pro.month == 1350

    def test_specific_deep_research_limits(self) -> None:
        dr = FEATURE_LIMITS["deep_research"]
        assert dr.free.day == 1
        assert dr.free.month == 5
        assert dr.pro.day == 100
        assert dr.pro.month == 2000


# ---------------------------------------------------------------------------
# Tests: get_feature_limits
# ---------------------------------------------------------------------------


class TestGetFeatureLimits:
    """Tests for the get_feature_limits function."""

    def test_known_feature(self) -> None:
        result = get_feature_limits("chat_messages")
        assert result is FEATURE_LIMITS["chat_messages"]

    def test_unknown_feature_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="Unknown feature key"):
            get_feature_limits("nonexistent_feature")

    def test_empty_string_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="Unknown feature key"):
            get_feature_limits("")

    def test_returns_same_object(self) -> None:
        """Should return the same TieredRateLimits instance from the dict."""
        a = get_feature_limits("web_search")
        b = get_feature_limits("web_search")
        assert a is b


# ---------------------------------------------------------------------------
# Tests: get_limits_for_plan
# ---------------------------------------------------------------------------


class TestGetLimitsForPlan:
    """Tests for get_limits_for_plan — tier-based limit retrieval."""

    def test_free_plan_returns_free_limits(self) -> None:
        result = get_limits_for_plan("chat_messages", PlanType.FREE)
        expected = FEATURE_LIMITS["chat_messages"].free
        assert result is expected

    def test_pro_plan_returns_pro_limits(self) -> None:
        result = get_limits_for_plan("chat_messages", PlanType.PRO)
        expected = FEATURE_LIMITS["chat_messages"].pro
        assert result is expected

    def test_free_plan_values_for_generate_image(self) -> None:
        result = get_limits_for_plan("generate_image", PlanType.FREE)
        assert result.day == 1
        assert result.month == 2

    def test_pro_plan_values_for_generate_image(self) -> None:
        result = get_limits_for_plan("generate_image", PlanType.PRO)
        assert result.day == 45
        assert result.month == 1350

    def test_unknown_feature_raises(self) -> None:
        with pytest.raises(ValueError, match="Unknown feature key"):
            get_limits_for_plan("does_not_exist", PlanType.FREE)

    def test_all_features_for_both_plans(self) -> None:
        """Every feature should be retrievable for both FREE and PRO."""
        for feature_key in FEATURE_LIMITS:
            free_result = get_limits_for_plan(feature_key, PlanType.FREE)
            pro_result = get_limits_for_plan(feature_key, PlanType.PRO)
            assert isinstance(free_result, RateLimitConfig)
            assert isinstance(pro_result, RateLimitConfig)


# ---------------------------------------------------------------------------
# Tests: get_reset_time
# ---------------------------------------------------------------------------


class TestGetResetTime:
    """Tests for get_reset_time — daily and monthly reset boundary calculation."""

    def test_daily_reset_is_next_midnight_utc(self) -> None:
        fake_now = datetime(2026, 3, 15, 14, 30, 0, tzinfo=UTC)
        expected = datetime(2026, 3, 16, 0, 0, 0, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = datetime

            result = get_reset_time(RateLimitPeriod.DAY)

        assert result == expected

    def test_monthly_reset_is_first_of_next_month(self) -> None:
        fake_now = datetime(2026, 3, 15, 10, 0, 0, tzinfo=UTC)
        expected = datetime(2026, 4, 1, 0, 0, 0, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = datetime

            result = get_reset_time(RateLimitPeriod.MONTH)

        assert result == expected

    def test_monthly_reset_december_rolls_to_january(self) -> None:
        fake_now = datetime(2026, 12, 25, 18, 0, 0, tzinfo=UTC)
        expected = datetime(2027, 1, 1, 0, 0, 0, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = datetime

            result = get_reset_time(RateLimitPeriod.MONTH)

        assert result == expected

    def test_daily_reset_at_midnight_returns_next_day(self) -> None:
        """If called exactly at midnight, the reset should still be the next midnight."""
        fake_now = datetime(2026, 6, 1, 0, 0, 0, tzinfo=UTC)
        expected = datetime(2026, 6, 2, 0, 0, 0, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = datetime

            result = get_reset_time(RateLimitPeriod.DAY)

        assert result == expected

    def test_monthly_reset_on_first_returns_next_month(self) -> None:
        fake_now = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
        expected = datetime(2026, 2, 1, 0, 0, 0, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = datetime

            result = get_reset_time(RateLimitPeriod.MONTH)

        assert result == expected

    def test_daily_reset_last_day_of_month(self) -> None:
        fake_now = datetime(2026, 2, 28, 23, 59, 59, tzinfo=UTC)
        expected = datetime(2026, 3, 1, 0, 0, 0, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now
            mock_dt.side_effect = datetime

            result = get_reset_time(RateLimitPeriod.DAY)

        assert result == expected

    def test_reset_time_is_in_the_future(self) -> None:
        """Reset time should always be in the future."""
        for period in RateLimitPeriod:
            result = get_reset_time(period)
            assert result > datetime.now(UTC)


# ---------------------------------------------------------------------------
# Tests: get_time_window_key
# ---------------------------------------------------------------------------


class TestGetTimeWindowKey:
    """Tests for get_time_window_key — Redis key formatting."""

    def test_daily_key_format(self) -> None:
        fake_now = datetime(2026, 3, 15, 14, 30, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now

            result = get_time_window_key(RateLimitPeriod.DAY)

        assert result == "20260315"

    def test_monthly_key_format(self) -> None:
        fake_now = datetime(2026, 3, 15, 14, 30, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now

            result = get_time_window_key(RateLimitPeriod.MONTH)

        assert result == "202603"

    def test_daily_key_single_digit_month_and_day(self) -> None:
        fake_now = datetime(2026, 1, 5, 0, 0, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now

            result = get_time_window_key(RateLimitPeriod.DAY)

        assert result == "20260105"

    def test_monthly_key_december(self) -> None:
        fake_now = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = fake_now

            result = get_time_window_key(RateLimitPeriod.MONTH)

        assert result == "202612"

    def test_daily_key_changes_at_midnight(self) -> None:
        before_midnight = datetime(2026, 6, 15, 23, 59, 59, tzinfo=UTC)
        after_midnight = datetime(2026, 6, 16, 0, 0, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = before_midnight
            key_before = get_time_window_key(RateLimitPeriod.DAY)

            mock_dt.now.return_value = after_midnight
            key_after = get_time_window_key(RateLimitPeriod.DAY)

        assert key_before == "20260615"
        assert key_after == "20260616"
        assert key_before != key_after

    def test_monthly_key_changes_at_month_boundary(self) -> None:
        end_of_march = datetime(2026, 3, 31, 23, 59, 59, tzinfo=UTC)
        start_of_april = datetime(2026, 4, 1, 0, 0, 0, tzinfo=UTC)

        with patch("app.config.rate_limits.datetime") as mock_dt:
            mock_dt.now.return_value = end_of_march
            key_march = get_time_window_key(RateLimitPeriod.MONTH)

            mock_dt.now.return_value = start_of_april
            key_april = get_time_window_key(RateLimitPeriod.MONTH)

        assert key_march == "202603"
        assert key_april == "202604"


# ---------------------------------------------------------------------------
# Tests: get_feature_info
# ---------------------------------------------------------------------------


class TestGetFeatureInfo:
    """Tests for the get_feature_info helper."""

    def test_known_feature_returns_configured_info(self) -> None:
        result = get_feature_info("chat_messages")
        assert result.title == "Chat Messages"
        assert result.description == "Send messages to AI assistants"

    def test_known_feature_returns_dict(self) -> None:
        result = get_feature_info("generate_image")
        assert isinstance(result, FeatureInfo)
        assert result.title
        assert result.description

    def test_unknown_feature_returns_generated_info(self) -> None:
        result = get_feature_info("some_unknown_feature")
        assert result.title == "Some Unknown Feature"
        assert "some_unknown_feature" in result.description

    def test_unknown_feature_title_formatting(self) -> None:
        result = get_feature_info("multi_word_feature_name")
        assert result.title == "Multi Word Feature Name"

    def test_unknown_feature_description_format(self) -> None:
        result = get_feature_info("xyz_action")
        assert result.description == "Usage for xyz_action"

    def test_all_configured_features_have_info(self) -> None:
        for key in FEATURE_LIMITS:
            result = get_feature_info(key)
            assert result.title, f"{key} has empty title"
            assert result.description, f"{key} has empty description"

    def test_deep_research_info(self) -> None:
        result = get_feature_info("deep_research")
        assert result.title == "Deep Research"
        assert "research" in result.description.lower()

    def test_empty_string_feature_returns_generated_info(self) -> None:
        result = get_feature_info("")
        assert isinstance(result, FeatureInfo)
        assert result.title == ""
        assert result.description == "Usage for "


@pytest.mark.unit
class TestActivityPolicy:
    def test_trigger_workflow_executions_never_counts_as_activity(self) -> None:
        """System-driven fires are not user actions: counting them let automation keep a user "active" forever and inflated the activity heatmap."""
        assert FEATURE_LIMITS["trigger_workflow_executions"].counts_as_activity is False


def _tier(
    free_day: int, free_month: int, pro_day: int, pro_month: int, title: str
) -> TieredRateLimits:
    return TieredRateLimits(
        free=RateLimitConfig(day=free_day, month=free_month),
        pro=RateLimitConfig(day=pro_day, month=pro_month),
        info=FeatureInfo(title=title, description=title),
    )


# One feature per branch of derive_pro_benefits, so every section and its
# ordering is observable.
_UPSELL_TABLE = {
    "hit": _tier(10, 300, 100, 3_000, "Hit"),
    "gated": _tier(0, 0, 5, 100, "Gated"),
    "uncapped": _tier(5, 150, 0, 0, "Uncapped"),
    "chat": _tier(0, 100, 0, 0, "Chat"),
    "x2": _tier(10, 300, 20, 600, "Times two"),
    "x5": _tier(10, 300, 50, 1_500, "Times five"),
    "x3": _tier(10, 300, 30, 900, "Times three"),
    # Exactly one Pro use a day: capped, so never "daily-uncapped", and a x1
    # multiplier that max_other always cuts off.
    "one": _tier(1, 30, 1, 30, "One"),
    "dead": _tier(0, 0, 0, 0, "Dead"),
}


@pytest.mark.unit
class TestDeriveProBenefits:
    """The upsell bullets come from the same table that enforces the limits, so the section order and the numbers in them are the contract."""

    @pytest.fixture(autouse=True)
    def upsell_table(self) -> Iterator[None]:
        with patch("app.config.rate_limits.FEATURE_LIMITS", _UPSELL_TABLE):
            yield

    def test_sections_come_in_order_hit_pro_only_uncapped_then_multipliers(self) -> None:
        assert derive_pro_benefits("hit") == [
            {"title": "Hit", "detail": "100 per day instead of 10"},
            {"title": "Gated", "detail": "included with Pro"},
            {"title": "Uncapped", "detail": "unlimited daily use"},
            {"title": "Chat", "detail": "unlimited daily messages"},
            {"title": "Times five", "detail": "50 per day instead of 10"},
            {"title": "Times three", "detail": "30 per day instead of 10"},
            {"title": "Times two", "detail": "20 per day instead of 10"},
        ]

    def test_max_other_bounds_only_the_multiplier_section(self) -> None:
        titles = [b["title"] for b in derive_pro_benefits("hit", max_other=1)]
        assert titles == ["Hit", "Gated", "Uncapped", "Chat", "Times five"]

    def test_the_hit_feature_is_not_repeated_where_it_would_also_qualify(self) -> None:
        # "hit" is a x10 multiplier and "uncapped" is daily-uncapped: each must
        # appear once, at the top, and never again in its natural section.
        assert [b["title"] for b in derive_pro_benefits("hit")].count("Hit") == 1
        titles = [b["title"] for b in derive_pro_benefits("uncapped")]
        assert titles[0] == "Uncapped"
        assert titles.count("Uncapped") == 1
        # ...and "hit", no longer the hit feature, leads the multipliers at x10.
        assert titles[1:4] == ["Gated", "Chat", "Hit"]

    def test_an_unknown_hit_feature_adds_nothing_and_breaks_nothing(self) -> None:
        titles = [b["title"] for b in derive_pro_benefits("no-such-feature")]
        assert titles == ["Gated", "Uncapped", "Chat", "Hit", "Times five", "Times three"]

    def test_a_feature_with_no_access_on_either_tier_is_never_advertised(self) -> None:
        assert "Dead" not in {b["title"] for b in derive_pro_benefits("hit")}


def _utc(year: int, month: int, day: int, hour: int = 0) -> datetime:
    return datetime(year, month, day, hour, tzinfo=UTC)


class TestBillingMonthWindow:
    """The Pro allowance month runs from billing day to billing day, not calendar month to month."""

    @pytest.mark.parametrize(
        ("billing_day", "now", "window", "reset"),
        [
            # mid-cycle, after this month's billing day
            (15, _utc(2026, 11, 20), "20261115", _utc(2026, 12, 15)),
            # before this month's billing day: the window opened last month
            (15, _utc(2026, 11, 3), "20261015", _utc(2026, 11, 15)),
            # exactly on the billing instant a new window opens
            (15, _utc(2026, 11, 15), "20261115", _utc(2026, 12, 15)),
            # December rolls into January
            (10, _utc(2026, 12, 20), "20261210", _utc(2027, 1, 10)),
            # January before the billing day reaches back into December
            (10, _utc(2027, 1, 2), "20261210", _utc(2027, 1, 10)),
            # day 31 clamps to February's end (non-leap)
            (31, _utc(2027, 2, 10), "20270131", _utc(2027, 2, 28)),
            # day 30 clamps to the leap-year February 29
            (30, _utc(2028, 3, 1), "20280229", _utc(2028, 3, 30)),
            # day 31 clamps to a 30-day month and returns to 31 after it
            (31, _utc(2026, 4, 30, 12), "20260430", _utc(2026, 5, 31)),
            (29, _utc(2027, 2, 28, 1), "20270228", _utc(2027, 3, 29)),
        ],
    )
    def test_the_window_is_anchored_on_the_billing_day(
        self, billing_day: int, now: datetime, window: str, reset: datetime
    ) -> None:
        assert billing_month_window(billing_day, now) == (window, reset)

    def test_no_billing_day_falls_back_to_the_calendar_month(self) -> None:
        assert billing_month_window(None, _utc(2026, 11, 20)) == ("202611", _utc(2026, 12, 1))


def test_connector_limits_are_the_conservative_defaults_each_plan_starts_with() -> None:
    calls = FEATURE_LIMITS["connector_calls"]
    seconds = FEATURE_LIMITS["connector_runner_seconds"]

    assert (calls.free.day, calls.free.month) == (20, 200)
    assert (calls.pro.day, calls.pro.month) == (1000, 20000)
    assert (seconds.free.day, seconds.free.month) == (900, 9000)
    assert (seconds.pro.day, seconds.pro.month) == (14400, 216000)
    assert seconds.counts_as_activity is False and calls.counts_as_activity is True


def test_a_plan_runs_a_fixed_number_of_connector_runners_at_once() -> None:
    assert connector_concurrent_runners(PlanType.FREE) == 1
    assert connector_concurrent_runners(PlanType.PRO) == 4
    # A plan this table does not know gets the free cap, never the paid one.
    assert connector_concurrent_runners(cast(PlanType, "enterprise")) == 1
    assert CONNECTOR_CONCURRENT_RUNNERS == {PlanType.FREE: 1, PlanType.PRO: 4}


def test_defining_a_connector_is_capped_per_day_on_every_plan() -> None:
    defines = FEATURE_LIMITS["define_connector"]

    assert (defines.free.day, defines.free.month) == (5, 150)
    assert (defines.pro.day, defines.pro.month) == (50, 1500)
