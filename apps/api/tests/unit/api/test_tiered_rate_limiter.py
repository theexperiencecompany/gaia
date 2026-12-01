"""Tests for tiered rate limiter middleware."""

from collections.abc import Coroutine
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
import redis.asyncio as aioredis

from app.api.v1.middleware.tiered_rate_limiter import (
    RateLimitExceededException,
    TieredRateLimiter,
)
from app.config.rate_limits import (
    FeatureInfo,
    RateLimitConfig,
    RateLimitPeriod,
    TieredRateLimits,
)
from app.decorators import tiered_rate_limit
from app.models.payment_models import PlanType
from app.models.usage_models import FeatureUsage, UsagePeriod
from app.models.user_models import AuthenticatedUser
from app.services.limit_upsell import LimitHitOrigin
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import RateLimitHit
from tests.helpers import rate_limit_detail

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


def _noop_create_task(coro, **kwargs):
    import asyncio as _asyncio

    if _asyncio.iscoroutine(coro):
        coro.close()
    return MagicMock()


# ---------------------------------------------------------------------------
# RateLimitExceededException
# ---------------------------------------------------------------------------


class TestRateLimitExceededException:
    def test_basic_exception(self) -> None:
        exc = RateLimitExceededException("file_upload")
        assert exc.status_code == 429
        assert rate_limit_detail(exc)["code"] == "rate_limit_exceeded"
        assert rate_limit_detail(exc)["feature"] == "file_upload"
        assert "plan_required" not in rate_limit_detail(exc)
        assert "reset_time" not in rate_limit_detail(exc)

    def test_with_plan_required(self) -> None:
        exc = RateLimitExceededException("file_upload", plan_required="pro")
        assert rate_limit_detail(exc)["plan_required"] == "pro"
        assert "Upgrade to Pro" in rate_limit_detail(exc)["message"]

    def test_with_reset_time(self) -> None:
        reset = datetime(2026, 4, 1, tzinfo=UTC)
        exc = RateLimitExceededException("file_upload", reset_time=reset)
        assert rate_limit_detail(exc)["reset_time"] == reset.isoformat()

    def test_with_all_fields(self) -> None:
        reset = datetime(2026, 4, 1, tzinfo=UTC)
        exc = RateLimitExceededException("file_upload", plan_required="pro", reset_time=reset)
        assert rate_limit_detail(exc)["plan_required"] == "pro"
        assert rate_limit_detail(exc)["reset_time"] == reset.isoformat()


# ---------------------------------------------------------------------------
# TieredRateLimiter helpers
# ---------------------------------------------------------------------------


def _tiered(free: RateLimitConfig, pro: RateLimitConfig) -> TieredRateLimits:
    return TieredRateLimits(free=free, pro=pro, info=FeatureInfo(title="Feature", description="d"))


MODULE = "app.api.v1.middleware.tiered_rate_limiter"


class TestPlanRequired:
    """The whole-feature gate: is "pro" the answer to a fully-zeroed plan?

    plan_required is what turns a 429 into an upgrade prompt in the UI, so a
    wrong answer either hides the paywall or shows it to someone who already paid.
    """

    @pytest.mark.parametrize(
        ("plan", "pro_limits", "expected"),
        [
            # A FREE user blocked from a feature Pro can reach — the upsell case.
            (PlanType.FREE, RateLimitConfig(day=10, month=100), "pro"),
            # Access counts if EITHER window is open, not only both, and a
            # single-call-a-day allowance is still access.
            (PlanType.FREE, RateLimitConfig(day=10, month=0), "pro"),
            (PlanType.FREE, RateLimitConfig(day=0, month=100), "pro"),
            (PlanType.FREE, RateLimitConfig(day=1, month=0), "pro"),
            (PlanType.FREE, RateLimitConfig(day=0, month=1), "pro"),
            # Pro cannot reach it either — upgrading would not help, so no prompt.
            (PlanType.FREE, RateLimitConfig(day=0, month=0), None),
            # Already on Pro: exhausted, not gated.
            (PlanType.PRO, RateLimitConfig(day=10, month=100), None),
        ],
    )
    def test_plan_required(
        self, plan: PlanType, pro_limits: RateLimitConfig, expected: str | None
    ) -> None:
        with patch(
            f"{MODULE}.get_feature_limits",
            return_value=_tiered(RateLimitConfig(day=0, month=0), pro_limits),
        ):
            assert TieredRateLimiter._plan_required("chat_messages", plan) == expected


class TestTieredRateLimiterHelpers:
    def setup_method(self) -> None:
        self.limiter = TieredRateLimiter()

    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    def test_get_redis_key(self, mock_twk: MagicMock) -> None:
        key = self.limiter._get_redis_key(USER_ID, "chat_messages", RateLimitPeriod.DAY)
        # The key embeds the enum repr, not .value
        assert f"rate_limit:{USER_ID}:chat_messages:" in key
        assert "20260320" in key
        mock_twk.assert_called_once_with(RateLimitPeriod.DAY)

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    def test_get_ttl_positive(self, mock_reset: MagicMock) -> None:
        future = datetime(2027, 3, 21, tzinfo=UTC)
        mock_reset.return_value = future
        ttl = self.limiter._get_ttl(RateLimitPeriod.DAY)
        assert isinstance(ttl, int)
        assert ttl > 0


# ---------------------------------------------------------------------------
# check_and_increment
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestCheckAndIncrement:
    def setup_method(self) -> None:
        self.limiter = TieredRateLimiter()
        self.redis = AsyncMock()
        self.limiter.redis = self.redis

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_under_limit_increments(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
        mock_reset: MagicMock,
    ) -> None:
        """When usage is under the limit, it should increment and return usage info."""
        from app.config.rate_limits import RateLimitConfig

        mock_limits.return_value = RateLimitConfig(day=100, month=1000)
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        self.redis.get = AsyncMock(return_value="5")

        # Mock pipeline
        pipe_mock = AsyncMock()
        pipe_mock.watch = AsyncMock()
        pipe_mock.multi = MagicMock()
        pipe_mock.incr = AsyncMock()
        pipe_mock.expire = AsyncMock()
        pipe_mock.execute = AsyncMock()
        pipe_mock.__aenter__ = AsyncMock(return_value=pipe_mock)
        pipe_mock.__aexit__ = AsyncMock(return_value=False)

        redis_mock = MagicMock()
        redis_mock.pipeline = MagicMock(return_value=pipe_mock)
        self.redis.redis = redis_mock

        with (
            patch(
                "app.api.v1.middleware.tiered_rate_limiter.spawn_background_task",
                side_effect=_noop_create_task,
            ),
            patch(
                "app.api.v1.middleware.tiered_rate_limiter.count_daily_actions", AsyncMock()
            ) as counted,
        ):
            result = await self.limiter.check_and_increment(USER_ID, "chat_messages", PlanType.PRO)

        assert "day" in result or "month" in result
        counted.assert_called_once_with(USER_ID)

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_over_limit_raises(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
        mock_reset: MagicMock,
    ) -> None:
        from app.config.rate_limits import RateLimitConfig

        mock_limits.return_value = RateLimitConfig(day=10, month=100)
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        # Current usage already at limit
        self.redis.get = AsyncMock(return_value="10")

        with pytest.raises(RateLimitExceededException) as exc_info:
            await self.limiter.check_and_increment(USER_ID, "chat_messages", PlanType.FREE)

        # A spent budget, not a paywall: the reset time tells the user when they
        # get more, and no upgrade prompt is offered.
        detail = rate_limit_detail(exc_info.value)
        assert detail["feature"] == "chat_messages"
        assert detail["current_plan"] == "free"
        assert detail["reset_time"] == datetime(2026, 4, 1, tzinfo=UTC).isoformat()
        assert "plan_required" not in detail

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_the_counter_read_is_scoped_to_this_user_feature_and_window(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
        mock_reset: MagicMock,
    ) -> None:
        """The Redis key is the scope; dropping the user, feature, or period from it shares one bucket across users or windows silently."""
        mock_limits.return_value = RateLimitConfig(day=10, month=100)
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        self.redis.get = AsyncMock(return_value="10")

        with pytest.raises(RateLimitExceededException):
            await self.limiter.check_and_increment(USER_ID, "chat_messages", PlanType.FREE)

        # Raises on the first exhausted window, so exactly the day key is read.
        self.redis.get.assert_awaited_once_with(
            f"rate_limit:{USER_ID}:chat_messages:{RateLimitPeriod.DAY}:20260320", int
        )
        mock_twk.assert_called_once_with(RateLimitPeriod.DAY)
        mock_reset.assert_called_once_with(RateLimitPeriod.DAY)

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    @pytest.mark.parametrize("period", ["day", "month"])
    async def test_a_plan_with_a_single_call_allowance_is_enforced_not_plan_gated(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
        mock_reset: MagicMock,
        period: str,
    ) -> None:
        """A 1-per-window allowance must reach the counter and be spendable once in either window, since the gate ANDs the two together."""
        mock_limits.return_value = RateLimitConfig(**{period: 1})
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        self.redis.get = AsyncMock(return_value=None)

        pipe_mock = AsyncMock()
        pipe_mock.watch = AsyncMock()
        pipe_mock.multi = MagicMock()
        pipe_mock.incr = AsyncMock()
        pipe_mock.expire = AsyncMock()
        pipe_mock.execute = AsyncMock()
        pipe_mock.__aenter__ = AsyncMock(return_value=pipe_mock)
        pipe_mock.__aexit__ = AsyncMock(return_value=False)
        redis_mock = MagicMock()
        redis_mock.pipeline = MagicMock(return_value=pipe_mock)
        redis_mock.incr = AsyncMock()
        redis_mock.expire = AsyncMock()
        self.redis.redis = redis_mock

        with patch(
            "app.api.v1.middleware.tiered_rate_limiter.spawn_background_task",
            side_effect=_noop_create_task,
        ):
            result = await self.limiter.check_and_increment(USER_ID, "chat_messages", PlanType.FREE)

        assert result[period].limit == 1
        assert result[period].used == 0

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_feature_limits")
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    async def test_a_fully_zeroed_plan_is_blocked_with_an_upgrade_prompt(
        self, mock_limits: MagicMock, mock_feature_limits: MagicMock
    ) -> None:
        """Day and month both 0 means no access; since Pro does have access, the 429 carries the upsell the paywall UI keys off."""
        mock_limits.return_value = RateLimitConfig(day=0, month=0)
        mock_feature_limits.return_value = _tiered(
            RateLimitConfig(day=0, month=0), RateLimitConfig(day=10, month=100)
        )

        with pytest.raises(RateLimitExceededException) as exc_info:
            await self.limiter.check_and_increment(USER_ID, "chat_messages", PlanType.FREE)

        detail = rate_limit_detail(exc_info.value)
        assert detail["feature"] == "chat_messages"
        assert detail["plan_required"] == "pro"
        assert detail["current_plan"] == "free"
        # Nothing to reset to — the gate is the plan, not a window.
        assert "reset_time" not in detail

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_zero_limit_counted_not_enforced(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
        mock_reset: MagicMock,
    ) -> None:
        """A zero-limit period is still counted (plain INCR, for usage charts) but never enforced, and must not appear in the returned usage info."""
        from app.config.rate_limits import RateLimitConfig

        # day=0 is counted-only; month=1000 is enforced.
        mock_limits.return_value = RateLimitConfig(day=0, month=1000)
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        self.redis.get = AsyncMock(return_value="5")

        pipe_mock = AsyncMock()
        pipe_mock.watch = AsyncMock()
        pipe_mock.multi = MagicMock()
        pipe_mock.incr = AsyncMock()
        pipe_mock.expire = AsyncMock()
        pipe_mock.execute = AsyncMock()
        pipe_mock.__aenter__ = AsyncMock(return_value=pipe_mock)
        pipe_mock.__aexit__ = AsyncMock(return_value=False)
        redis_mock = MagicMock()
        redis_mock.pipeline = MagicMock(return_value=pipe_mock)
        redis_mock.incr = AsyncMock()
        redis_mock.expire = AsyncMock()
        self.redis.redis = redis_mock

        with patch(
            "app.api.v1.middleware.tiered_rate_limiter.spawn_background_task",
            side_effect=_noop_create_task,
        ):
            result = await self.limiter.check_and_increment(USER_ID, "chat_messages", PlanType.PRO)

        # day period (limit=0) must be absent from enforcement info but still counted.
        assert "day" not in result
        assert "month" in result
        redis_mock.incr.assert_awaited_once()

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_no_redis_connection_raises(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
        mock_reset: MagicMock,
    ) -> None:
        from app.config.rate_limits import RateLimitConfig

        mock_limits.return_value = RateLimitConfig(day=100, month=1000)
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        self.redis.get = AsyncMock(return_value="5")
        self.redis.redis = None

        with pytest.raises(Exception, match="Redis connection not available"):
            await self.limiter.check_and_increment(USER_ID, "chat_messages", PlanType.FREE)

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_watch_error_retries(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
        mock_reset: MagicMock,
    ) -> None:
        """WatchError should cause a retry in the pipeline loop."""
        from app.config.rate_limits import RateLimitConfig

        mock_limits.return_value = RateLimitConfig(day=100, month=0)
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        self.redis.get = AsyncMock(return_value="5")

        pipe_mock = AsyncMock()
        call_count = 0

        async def watch_side_effect(*args: object, **kwargs: object) -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise aioredis.WatchError()

        pipe_mock.watch = AsyncMock(side_effect=watch_side_effect)
        pipe_mock.multi = MagicMock()
        pipe_mock.incr = AsyncMock()
        pipe_mock.expire = AsyncMock()
        pipe_mock.execute = AsyncMock()
        pipe_mock.__aenter__ = AsyncMock(return_value=pipe_mock)
        pipe_mock.__aexit__ = AsyncMock(return_value=False)

        redis_mock = MagicMock()
        redis_mock.pipeline = MagicMock(return_value=pipe_mock)
        # month=0 takes the counted-not-enforced plain INCR path.
        redis_mock.incr = AsyncMock()
        redis_mock.expire = AsyncMock()
        self.redis.redis = redis_mock

        with patch(
            "app.api.v1.middleware.tiered_rate_limiter.spawn_background_task",
            side_effect=_noop_create_task,
        ):
            await self.limiter.check_and_increment(USER_ID, "chat_messages", PlanType.FREE)

        assert call_count == 2  # First attempt fails, second succeeds

    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_concurrent_limit_exceeded_in_pipeline(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
        mock_reset: MagicMock,
    ) -> None:
        """If current val hits limit inside pipeline, it should raise."""
        from app.config.rate_limits import RateLimitConfig

        mock_limits.return_value = RateLimitConfig(day=10, month=0)
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        # First check returns 9 (under limit), but pipeline read returns 10
        self.redis.get = AsyncMock(side_effect=["9", "10"])

        pipe_mock = AsyncMock()
        pipe_mock.watch = AsyncMock()
        pipe_mock.unwatch = AsyncMock()
        pipe_mock.__aenter__ = AsyncMock(return_value=pipe_mock)
        pipe_mock.__aexit__ = AsyncMock(return_value=False)

        redis_mock = MagicMock()
        redis_mock.pipeline = MagicMock(return_value=pipe_mock)
        self.redis.redis = redis_mock

        with patch(
            "app.api.v1.middleware.tiered_rate_limiter.spawn_background_task",
            side_effect=_noop_create_task,
        ):
            with pytest.raises(RateLimitExceededException) as exc_info:
                await self.limiter.check_and_increment(USER_ID, "chat_messages", PlanType.FREE)

        # Losing the race still owes the caller the truth about which window
        # they hit and when it reopens — the reset has to come from THIS period.
        pipe_mock.unwatch.assert_awaited_once()
        # The in-transaction re-read must be of the very key WATCH guards.
        day_key = f"rate_limit:{USER_ID}:chat_messages:{RateLimitPeriod.DAY}:20260320"
        pipe_mock.watch.assert_awaited_once_with(day_key)
        assert self.redis.get.await_args_list == [call(day_key, int), call(day_key, int)]
        mock_reset.assert_called_with(RateLimitPeriod.DAY)
        detail = rate_limit_detail(exc_info.value)
        assert detail["reset_time"] == datetime(2026, 4, 1, tzinfo=UTC).isoformat()
        assert "plan_required" not in detail


# ---------------------------------------------------------------------------
# _sync_usage_real_time
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestSyncUsageRealTime:
    def setup_method(self) -> None:
        self.limiter = TieredRateLimiter()
        self.redis = AsyncMock()
        self.limiter.redis = self.redis

    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.UsageService.save_usage_snapshot",
        new_callable=AsyncMock,
    )
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    async def test_snapshots_feature_usage(
        self,
        mock_reset: MagicMock,
        mock_save: AsyncMock,
    ) -> None:
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        usage = FeatureUsage(
            feature_key="chat_messages",
            feature_title="Chat Messages",
            period=UsagePeriod.DAY,
            used=3,
            limit=0,
            reset_time=datetime(2026, 4, 1, tzinfo=UTC),
        )
        self.limiter._collect_feature_usage = AsyncMock(return_value=[usage])  # type: ignore[method-assign]  # test monkeypatches the limiter method with an AsyncMock

        await self.limiter._sync_usage_real_time(USER_ID, "chat_messages", PlanType.PRO)

        mock_save.assert_called_once()
        snapshot = mock_save.call_args[0][0]
        assert snapshot.plan_type == "pro"
        assert [f.feature_key for f in snapshot.features] == ["chat_messages"]

    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.UsageService.save_usage_snapshot",
        new_callable=AsyncMock,
    )
    async def test_no_usage_means_no_snapshot(self, mock_save: AsyncMock) -> None:
        self.limiter._collect_feature_usage = AsyncMock(return_value=[])  # type: ignore[method-assign]  # test monkeypatches the limiter method with an AsyncMock

        await self.limiter._sync_usage_real_time(USER_ID, "chat_messages", PlanType.PRO)

        mock_save.assert_not_called()

    @patch("app.api.v1.middleware.tiered_rate_limiter.log")
    async def test_error_logged_not_raised(self, mock_log: MagicMock) -> None:
        self.limiter._collect_feature_usage = AsyncMock(  # type: ignore[method-assign]  # test monkeypatches the limiter method with an AsyncMock
            side_effect=RuntimeError("boom")
        )

        # Should not raise
        await self.limiter._sync_usage_real_time(USER_ID, "chat_messages", PlanType.PRO)

        mock_log.error.assert_called_once()


# ---------------------------------------------------------------------------
# _collect_feature_usage
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestCollectFeatureUsage:
    def setup_method(self) -> None:
        self.limiter = TieredRateLimiter()
        self.redis = AsyncMock()
        self.limiter.redis = self.redis

    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_feature_info",
        return_value=FeatureInfo(title="Chat", description="Chat messages"),
    )
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_reset_time")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.FEATURE_LIMITS",
        {"test_feat": MagicMock()},
    )
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_collects_active_usage(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
        mock_reset: MagicMock,
        mock_info: MagicMock,
    ) -> None:
        from app.config.rate_limits import RateLimitConfig

        mock_limits.return_value = RateLimitConfig(day=100, month=0)
        mock_reset.return_value = datetime(2026, 4, 1, tzinfo=UTC)
        self.redis.get = AsyncMock(return_value="5")

        result = await self.limiter._collect_feature_usage(USER_ID, PlanType.PRO)
        # Both periods are collected — the zero-limit month is counted too so
        # usage charts have data where no cap applies (limit stays 0).
        assert len(result) == 2
        assert {r.period.value for r in result} == {"day", "month"}
        assert all(r.feature_key == "test_feat" and r.used == 5 for r in result)
        month_row = next(r for r in result if r.period.value == "month")
        assert month_row.limit == 0

    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.FEATURE_LIMITS",
        {"test_feat": MagicMock()},
    )
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_handles_redis_exception(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
    ) -> None:
        from app.config.rate_limits import RateLimitConfig

        mock_limits.return_value = RateLimitConfig(day=100, month=0)
        self.redis.get = AsyncMock(side_effect=RuntimeError("redis down"))

        result = await self.limiter._collect_feature_usage(USER_ID, PlanType.PRO)
        # Exceptions are skipped, so result is empty
        assert result == []

    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.FEATURE_LIMITS",
        {"test_feat": MagicMock()},
    )
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_skips_zero_usage(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
    ) -> None:
        from app.config.rate_limits import RateLimitConfig

        mock_limits.return_value = RateLimitConfig(day=100, month=0)
        self.redis.get = AsyncMock(return_value="0")

        result = await self.limiter._collect_feature_usage(USER_ID, PlanType.PRO)
        assert result == []

    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.FEATURE_LIMITS",
        {"test_feat": MagicMock()},
    )
    @patch("app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan")
    @patch(
        "app.api.v1.middleware.tiered_rate_limiter.get_time_window_key",
        return_value="20260320",
    )
    async def test_handles_invalid_redis_value(
        self,
        mock_twk: MagicMock,
        mock_limits: MagicMock,
    ) -> None:
        from app.config.rate_limits import RateLimitConfig

        mock_limits.return_value = RateLimitConfig(day=100, month=0)
        self.redis.get = AsyncMock(return_value="not_a_number")

        result = await self.limiter._collect_feature_usage(USER_ID, PlanType.PRO)
        assert result == []


# ---------------------------------------------------------------------------
# tiered_rate_limit decorator
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestTieredRateLimitDecorator:
    @patch("app.decorators.rate_limiting.tiered_limiter")
    @patch("app.decorators.rate_limiting.payment_service")
    async def test_decorator_with_user_in_kwargs(
        self, mock_pay: MagicMock, mock_limiter: MagicMock
    ) -> None:
        mock_pay.get_cached_plan_type = AsyncMock(return_value=PlanType.PRO)
        mock_limiter.check_and_increment = AsyncMock(return_value={})

        @tiered_rate_limit("file_upload")
        async def my_endpoint(user: AuthenticatedUser | None = None) -> str:
            return "ok"

        result = await my_endpoint(user=AuthenticatedUser(user_id="u1"))
        assert result == "ok"
        mock_limiter.check_and_increment.assert_called_once()

    @patch("app.decorators.rate_limiting.tiered_limiter")
    @patch("app.decorators.rate_limiting.payment_service")
    async def test_decorator_with_user_in_args(
        self, mock_pay: MagicMock, mock_limiter: MagicMock
    ) -> None:
        mock_pay.get_cached_plan_type = AsyncMock(return_value=PlanType.FREE)
        mock_limiter.check_and_increment = AsyncMock(return_value={})

        @tiered_rate_limit("file_upload")
        async def my_endpoint(user: AuthenticatedUser) -> str:
            return "ok"

        result = await my_endpoint(AuthenticatedUser(user_id="u1"))
        assert result == "ok"

    async def test_decorator_skips_when_no_user(self) -> None:
        @tiered_rate_limit("file_upload")
        async def my_endpoint() -> str:
            return "ok"

        result = await my_endpoint()
        assert result == "ok"

    @patch("app.decorators.rate_limiting.payment_service")
    async def test_decorator_raises_401_when_no_user_id(self, mock_pay: MagicMock) -> None:
        from fastapi import HTTPException

        @tiered_rate_limit("file_upload")
        async def my_endpoint(user: AuthenticatedUser | None = None) -> str:
            return "ok"

        with pytest.raises(HTTPException) as exc_info:
            await my_endpoint(user=AuthenticatedUser(user_id="", email="no_id"))
        assert exc_info.value.status_code == 401

    @pytest.mark.parametrize("plan", [PlanType.FREE, PlanType.PRO])
    @patch("app.decorators.rate_limiting.tiered_limiter")
    @patch("app.decorators.rate_limiting.payment_service")
    async def test_decorator_forwards_the_cached_plan_unchanged(
        self, mock_pay: MagicMock, mock_limiter: MagicMock, plan: PlanType
    ) -> None:
        """The decorator meters exactly the tier get_cached_plan_type resolved — the None-to-FREE default lives there, not here."""
        mock_pay.get_cached_plan_type = AsyncMock(return_value=plan)
        mock_limiter.check_and_increment = AsyncMock(return_value={})

        @tiered_rate_limit("file_upload")
        async def my_endpoint(user: AuthenticatedUser | None = None) -> str:
            return "ok"

        await my_endpoint(user=AuthenticatedUser(user_id="u1"))
        mock_pay.get_cached_plan_type.assert_awaited_once_with("u1")
        assert mock_limiter.check_and_increment.call_args.kwargs["user_plan"] is plan


# ---------------------------------------------------------------------------
# Upsell side effects on exceed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
class TestUpsellOnExceed:
    """The exceed seam must reach the real upsell with the caller's identity."""

    def setup_method(self) -> None:
        self.limiter = TieredRateLimiter()
        self.redis = AsyncMock()
        self.limiter.redis = self.redis

    async def _exceed(
        self, origin: LimitHitOrigin | None = None
    ) -> tuple[MagicMock, AsyncMock, AsyncMock]:
        """Trip the plan gate for a FREE user, run the spawned upsell inline."""
        from app.config.rate_limits import RateLimitConfig

        spawned: list[Coroutine[object, object, None]] = []
        with (
            patch(
                "app.api.v1.middleware.tiered_rate_limiter.get_limits_for_plan",
                return_value=RateLimitConfig(day=0, month=0),
            ),
            patch(
                "app.services.limit_upsell.spawn_background_task",
                side_effect=spawned.append,
            ),
            patch("app.services.limit_upsell.capture") as capture,
            patch("app.services.limit_upsell.send_limit_reached_email") as upsell_email,
            patch("app.services.limit_upsell.send_workflows_paused_email") as paused_email,
        ):
            with pytest.raises(RateLimitExceededException):
                await self.limiter.check_and_increment(
                    USER_ID, "chat_messages", PlanType.FREE, origin=origin
                )
            for coro in spawned:
                await coro
        return capture, upsell_email, paused_email

    async def test_interactive_exceed_sends_upsell_for_this_user(self) -> None:
        capture, upsell_email, paused_email = await self._exceed()

        capture.assert_called_once_with(
            UserId(USER_ID),
            RateLimitHit(feature="chat_messages", origin="interactive", plan="free"),
        )
        upsell_email.assert_awaited_once_with(USER_ID, "chat_messages")
        paused_email.assert_not_awaited()

    async def test_background_exceed_sends_workflows_paused_note(self) -> None:
        capture, upsell_email, paused_email = await self._exceed(origin=LimitHitOrigin.BACKGROUND)

        capture.assert_called_once_with(
            UserId(USER_ID), RateLimitHit(feature="chat_messages", origin="background", plan="free")
        )
        paused_email.assert_awaited_once_with(USER_ID)
        upsell_email.assert_not_awaited()


_SECONDS = "connector_runner_seconds"


def _noop_logged_task(name: str, coro: Coroutine[object, object, object], **_: object) -> None:
    coro.close()


@pytest.mark.usefixtures("fake_redis")
class TestChargedByAmount:
    """A feature charged after the fact: checked with amount 0, charged with record_usage."""

    def setup_method(self) -> None:
        self.limiter = TieredRateLimiter()

    async def _used(self, period: RateLimitPeriod) -> int:
        key = self.limiter._get_redis_key(USER_ID, _SECONDS, period)
        return int(await self.limiter.redis.get(key, int) or 0)

    async def test_record_usage_adds_the_amount_to_the_day_and_the_month_and_never_refuses(
        self,
    ) -> None:
        with patch(f"{MODULE}.spawn_logged_task", side_effect=_noop_logged_task) as synced:
            await self.limiter.record_usage(USER_ID, _SECONDS, PlanType.FREE, 600)
            await self.limiter.record_usage(USER_ID, _SECONDS, PlanType.FREE, 600)

        assert await self._used(RateLimitPeriod.DAY) == 1200
        assert await self._used(RateLimitPeriod.MONTH) == 1200
        assert synced.call_count == 2
        assert synced.call_args.args[0] == "usage_sync"
        assert synced.call_args.kwargs["feature_key"] == _SECONDS

    @pytest.mark.parametrize("amount", [0, -3])
    async def test_recording_nothing_touches_no_counter(self, amount: int) -> None:
        with patch(f"{MODULE}.spawn_logged_task", side_effect=_noop_logged_task) as synced:
            await self.limiter.record_usage(USER_ID, _SECONDS, PlanType.FREE, amount)

        assert await self._used(RateLimitPeriod.DAY) == 0
        synced.assert_not_called()

    async def test_a_recorded_counter_expires_with_its_window(self) -> None:
        with patch(f"{MODULE}.spawn_logged_task", side_effect=_noop_logged_task):
            await self.limiter.record_usage(USER_ID, _SECONDS, PlanType.FREE, 5)

        assert self.limiter.redis.redis is not None
        day = self.limiter._get_redis_key(USER_ID, _SECONDS, RateLimitPeriod.DAY)
        month = self.limiter._get_redis_key(USER_ID, _SECONDS, RateLimitPeriod.MONTH)
        assert 0 < await self.limiter.redis.redis.ttl(day) <= 86_400
        assert await self.limiter.redis.redis.ttl(month) > 0

    async def test_a_check_of_amount_zero_counts_nothing_and_refuses_once_the_day_is_spent(
        self,
    ) -> None:
        with (
            patch(f"{MODULE}.spawn_logged_task", side_effect=_noop_logged_task),
            patch(f"{MODULE}.spawn_background_task", side_effect=_noop_create_task),
            patch(f"{MODULE}.capture_limit_hit"),
            patch(f"{MODULE}.schedule_limit_upsell"),
        ):
            before = await self.limiter.check_and_increment(
                USER_ID, _SECONDS, PlanType.FREE, amount=0
            )
            await self.limiter.record_usage(USER_ID, _SECONDS, PlanType.FREE, 899)
            await self.limiter.check_and_increment(USER_ID, _SECONDS, PlanType.FREE, amount=0)
            assert await self._used(RateLimitPeriod.DAY) == 899
            await self.limiter.record_usage(USER_ID, _SECONDS, PlanType.FREE, 1)
            with pytest.raises(RateLimitExceededException):
                await self.limiter.check_and_increment(USER_ID, _SECONDS, PlanType.FREE, amount=0)
            # The paid plan's day is far from spent at the same count.
            await self.limiter.check_and_increment(USER_ID, _SECONDS, PlanType.PRO, amount=0)

        assert before["day"].used == 0 and before["day"].limit == 900
        assert await self._used(RateLimitPeriod.DAY) == 900

    async def test_a_use_counts_its_amount_in_both_windows(self) -> None:
        with (
            patch(f"{MODULE}.spawn_logged_task", side_effect=_noop_logged_task),
            patch(f"{MODULE}.spawn_background_task", side_effect=_noop_create_task),
        ):
            await self.limiter.check_and_increment(USER_ID, _SECONDS, PlanType.FREE, amount=7)
            await self.limiter.check_and_increment(USER_ID, "connector_calls", PlanType.FREE)

        assert await self._used(RateLimitPeriod.DAY) == 7
        assert await self._used(RateLimitPeriod.MONTH) == 7
        calls = self.limiter._get_redis_key(USER_ID, "connector_calls", RateLimitPeriod.DAY)
        assert int(await self.limiter.redis.get(calls, int) or 0) == 1


@pytest.mark.usefixtures("fake_redis")
class TestChargedByAmountEdges:
    def setup_method(self) -> None:
        self.limiter = TieredRateLimiter()

    async def test_a_window_with_no_limit_still_counts_the_whole_amount(self) -> None:
        """chat_messages has no daily limit on the free plan: counted, never enforced."""
        with (
            patch(f"{MODULE}.spawn_logged_task", side_effect=_noop_logged_task),
            patch(f"{MODULE}.spawn_background_task", side_effect=_noop_create_task),
            patch(f"{MODULE}.count_daily_actions", MagicMock()),
        ):
            await self.limiter.check_and_increment(
                USER_ID, "chat_messages", PlanType.FREE, amount=5
            )

        day = self.limiter._get_redis_key(USER_ID, "chat_messages", RateLimitPeriod.DAY)
        assert int(await self.limiter.redis.get(day, int) or 0) == 5

    async def test_recording_without_redis_says_so(self) -> None:
        with (
            patch.object(self.limiter.redis, "redis", None),
            pytest.raises(Exception, match="^Redis connection not available$"),
        ):
            await self.limiter.record_usage(USER_ID, _SECONDS, PlanType.FREE, 5)

    async def test_a_recorded_charge_resyncs_that_users_usage_snapshot(self) -> None:
        synced = MagicMock(return_value="sync-coroutine")
        spawned = MagicMock()
        with (
            patch.object(self.limiter, "_sync_usage_real_time", synced),
            patch(f"{MODULE}.spawn_logged_task", spawned),
        ):
            await self.limiter.record_usage(USER_ID, _SECONDS, PlanType.PRO, 5)

        synced.assert_called_once_with(
            user_id=USER_ID, feature_key=_SECONDS, user_plan=PlanType.PRO
        )
        spawned.assert_called_once_with(
            "usage_sync", "sync-coroutine", user={"id": USER_ID}, feature_key=_SECONDS
        )
