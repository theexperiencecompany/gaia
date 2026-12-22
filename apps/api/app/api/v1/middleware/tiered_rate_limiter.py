"""
Tiered rate limiting engine.

Provides the TieredRateLimiter (Redis-backed per-user, per-feature daily and
monthly counters), the tiered_limiter singleton, and the 429 exception types.
The @tiered_rate_limit endpoint decorator that wraps this engine lives in
app.decorators.rate_limiting (the canonical home for rate-limit decorators).
"""

import asyncio
from datetime import UTC, datetime
from typing import ParamSpec, TypeVar

from fastapi import HTTPException
import redis.asyncio as redis

from app.config.rate_limits import (
    FEATURE_LIMITS,
    RateLimitConfig,
    RateLimitPeriod,
    get_feature_info,
    get_feature_limits,
    get_limits_for_plan,
    get_reset_time,
    get_time_window_key,
)
from app.config.settings import settings
from app.constants import fixed_messages
from app.constants.cache import RATE_LIMIT_KEY_PREFIX
from app.constants.http import RATE_LIMIT_EXCEEDED_CODE
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.models.payment_models import PlanType
from app.models.usage_models import (
    FeatureUsage,
    UsageInfo,
    UsagePeriod,
    UserUsageSnapshot,
)
from app.services.cost_budget import format_reset_date
from app.services.limit_upsell import (
    LimitHitOrigin,
    capture_limit_hit,
    current_limit_origin,
    schedule_limit_upsell,
)
from app.services.usage_service import UsageService
from shared.py.analytics import UserId
from shared.py.wide_events import log, spawn_logged_task

# UsageInfo is imported (not defined here) but re-exported for callers that
# read a limiter result — explicit re-export required under no_implicit_reexport.
__all__ = ["UsageInfo"]

P = ParamSpec("P")
R = TypeVar("R")


def _quota_line(
    feature: str,
    plan_required: str | None,
    reset_time: datetime | None,
    period: RateLimitPeriod | None,
) -> str:
    """Say which limit bound, in the feature's own name: a plan gate, or a spent day or month."""
    name = get_feature_info(feature).title.lower()
    if plan_required:
        return fixed_messages.PLAN_REQUIRED.format(
            feature=name.capitalize(), plan=plan_required.capitalize()
        )
    if period is RateLimitPeriod.DAY:
        return fixed_messages.QUOTA_USED_TODAY.format(feature=name)
    if period is RateLimitPeriod.MONTH and reset_time is not None:
        return fixed_messages.QUOTA_USED_THIS_MONTH.format(
            feature=name, resets=format_reset_date(reset_time)
        )
    return fixed_messages.QUOTA_USED.format(feature=name)


class RateLimitExceededException(HTTPException):
    """429 carrying the feature, required plan (when gated), and reset time."""

    def __init__(
        self,
        feature: str,
        plan_required: str | None = None,
        reset_time: datetime | None = None,
        message: str | None = None,
        current_plan: str | None = None,
        period: RateLimitPeriod | None = None,
    ) -> None:
        text = message or _quota_line(feature, plan_required, reset_time, period)
        detail = {"code": RATE_LIMIT_EXCEEDED_CODE, "feature": feature, "message": text}
        if plan_required:
            detail["plan_required"] = plan_required
        if reset_time:
            detail["reset_time"] = reset_time.isoformat()
        # The user's actual plan travels with the 429 so every surface (chat
        # toast, workflow-pause notification, bot notice) can suppress the
        # upgrade pitch for a user who is already on the top tier.
        if current_plan:
            detail["current_plan"] = current_plan
        # Which window bound, so a client can tell a used-up month from a day that resets soon.
        if period:
            detail["period"] = period.value

        # Kept as attributes so consumers that rewrite ``detail`` (e.g. the
        # agent-facing exception conversion) can still read the gate and reset.
        self.plan_required = plan_required
        self.reset_time = reset_time
        self.message = text

        super().__init__(status_code=429, detail=detail)


class CostBudgetExceededException(RateLimitExceededException):
    """429 raised when a rolling USD cost budget (not a count limit) binds.

    Same wire shape as the count-limit 429, plus the period that bound, so callers (the
    workflow worker, the clients) can branch on the cause. Its message is the fixed line for
    that limit (app.constants.fixed_messages).
    """

    def __init__(
        self,
        feature: str,
        plan_required: str | None = None,
        reset_time: datetime | None = None,
        current_plan: str | None = None,
        *,
        period: RateLimitPeriod = RateLimitPeriod.DAY,
        message: str | None = None,
    ):
        if period is RateLimitPeriod.DAY and message is None:
            message = fixed_messages.DAILY_REFUSAL + (
                fixed_messages.PRO_LIFTS_IT if plan_required else ""
            )
        self.period = period
        super().__init__(
            feature,
            plan_required,
            reset_time,
            message=message,
            current_plan=current_plan,
            period=period,
        )


class TieredRateLimiter:
    """Redis-backed per-user, per-feature counters across daily/monthly windows."""

    def __init__(self) -> None:
        self.redis = redis_cache

    def _get_redis_key(self, user_id: str, feature: str, period: RateLimitPeriod) -> str:
        time_window = get_time_window_key(period)
        return f"{RATE_LIMIT_KEY_PREFIX}:{user_id}:{feature}:{period}:{time_window}"

    def _get_ttl(self, period: RateLimitPeriod) -> int:
        reset_time = get_reset_time(period)
        return int((reset_time - datetime.now(UTC)).total_seconds())

    async def check_and_increment(
        self,
        user_id: str,
        feature_key: str,
        user_plan: PlanType,
        origin: LimitHitOrigin | None = None,
        # How much this use counts; 0 only checks, for a feature record_usage charges later.
        amount: int = 1,
    ) -> dict[str, UsageInfo]:
        """Enforce all limits for a feature, then atomically count this use.

        Raises RateLimitExceededException when exhausted or the plan lacks
        access. Every exceed for a FREE user also fires upsell side effects
        (analytics + weekly-deduped email); origin picks interactive upsell
        vs background workflows-paused note.
        """
        origin = origin or current_limit_origin()
        # Checked here rather than inside `_check_and_increment` so the bypass
        # also skips the upsell side effects: a dev run must not fire analytics
        # or send a user an upgrade email.
        if settings.DEV_UNLIMITED_RATE_LIMITS:
            return {}
        try:
            return await self._check_and_increment(user_id, feature_key, user_plan, amount)
        except RateLimitExceededException:
            capture_limit_hit(UserId(user_id), feature_key, user_plan, origin=origin)
            schedule_limit_upsell(user_id, feature_key, user_plan, origin)
            raise

    @staticmethod
    def _plan_required(feature_key: str, user_plan: PlanType) -> str | None:
        """Return "pro" when a FREE user needs the paid tier to reach this feature."""
        paid_limits = get_feature_limits(feature_key).pro
        paid_has_access = paid_limits.day > 0 or paid_limits.month > 0
        return "pro" if (user_plan == PlanType.FREE and paid_has_access) else None

    async def _snapshot_usage(
        self,
        user_id: str,
        feature_key: str,
        user_plan: PlanType,
        current_limits: RateLimitConfig,
        *,
        enforce: bool,
    ) -> dict[str, UsageInfo]:
        """Read current counters; raise when any non-zero window is exhausted.

        enforce=False (a deployment without usage limits) reads and returns
        the same counters but never raises: usage stays tracked while limits
        stop applying.
        """
        usage_info: dict[str, UsageInfo] = {}
        for period in [RateLimitPeriod.DAY, RateLimitPeriod.MONTH]:
            limit = getattr(current_limits, period.value)
            if limit <= 0:
                continue

            redis_key = self._get_redis_key(user_id, feature_key, period)
            current_usage = await self.redis.get(redis_key, int)
            used = int(current_usage) if current_usage else 0
            reset_time = get_reset_time(period)

            usage_info[period.value] = UsageInfo(used=used, limit=limit, reset_time=reset_time)

            if enforce and used >= limit:
                # No plan_required: an exhausted window is a spent budget, not a
                # paywall — both are only reachable when the caller's own limit for
                # this period is non-zero, so the two never coincide.
                raise RateLimitExceededException(
                    feature_key, reset_time=reset_time, current_plan=user_plan.value, period=period
                )
        return usage_info

    async def _check_and_increment(
        self,
        user_id: str,
        feature_key: str,
        user_plan: PlanType,
        amount: int,
    ) -> dict[str, UsageInfo]:
        # Without enforcement every raise below is skipped while counters and
        # rollups continue, so usage charts still read true.
        enforce = settings.deployment.enforces_usage_limits

        current_limits = get_limits_for_plan(feature_key, user_plan)
        usage_info = {}

        # Plan gate: a plan with day and month both 0 has no access at all —
        # the per-period loop in _snapshot_usage skips 0 limits, so without this
        # a fully-zeroed plan would be unlimited instead of blocked.
        if enforce and current_limits.day <= 0 and current_limits.month <= 0:
            raise RateLimitExceededException(
                feature_key,
                self._plan_required(feature_key, user_plan),
                current_plan=user_plan.value,
            )

        usage_info.update(
            await self._snapshot_usage(
                user_id, feature_key, user_plan, current_limits, enforce=enforce
            )
        )

        if amount == 0:
            return usage_info

        # Increment usage atomically. Unlimited periods (limit 0) are still
        # COUNTED — a plain INCR with no enforcement — so usage charts (e.g. a
        # pro user's day-by-day messages) have data even where no cap applies.
        for period in [RateLimitPeriod.DAY, RateLimitPeriod.MONTH]:
            limit = getattr(current_limits, period.value)

            redis_key = self._get_redis_key(user_id, feature_key, period)
            ttl = self._get_ttl(period)

            if not self.redis.redis:
                raise Exception("Redis connection not available")

            if limit <= 0:
                await self.redis.redis.incr(redis_key, amount)
                await self.redis.redis.expire(redis_key, ttl)
                continue

            # Use Redis pipeline with WATCH for atomic check-and-increment
            async with self.redis.redis.pipeline() as pipe:
                while True:
                    try:
                        # Watch the key for changes
                        await pipe.watch(redis_key)

                        # Get current value
                        current_val = await self.redis.get(redis_key, int)
                        current_val = int(current_val) if current_val else 0

                        # Double-check limit hasn't been exceeded by concurrent requests
                        if enforce and current_val >= limit:
                            await pipe.unwatch()
                            # No plan_required, for the same reason as in
                            # _snapshot_usage: this branch needs limit > 0.
                            raise RateLimitExceededException(
                                feature_key,
                                reset_time=get_reset_time(period),
                                current_plan=user_plan.value,
                                period=period,
                            )

                        # Execute atomic increment
                        pipe.multi()
                        await pipe.incr(redis_key, amount)
                        await pipe.expire(redis_key, ttl)
                        await pipe.execute()
                        break  # Success, exit retry loop

                    except redis.WatchError:
                        # Key was modified, retry the transaction
                        continue

        # Real-time usage sync after rate limit usage
        spawn_logged_task(
            "usage_sync",
            self._sync_usage_real_time(
                user_id=user_id,
                feature_key=feature_key,
                user_plan=user_plan,
            ),
            user={"id": user_id},
            feature_key=feature_key,
        )

        return usage_info

    async def record_usage(
        self, user_id: str, feature_key: str, user_plan: PlanType, amount: int
    ) -> None:
        """Add amount to a feature's counters for work already done; never refuses.

        The next check_and_increment of the feature refuses once a window is spent.
        """
        if amount <= 0:
            return
        if not self.redis.redis:
            raise Exception("Redis connection not available")
        for period in (RateLimitPeriod.DAY, RateLimitPeriod.MONTH):
            redis_key = self._get_redis_key(user_id, feature_key, period)
            await self.redis.redis.incr(redis_key, amount)
            await self.redis.redis.expire(redis_key, self._get_ttl(period))
        spawn_logged_task(
            "usage_sync",
            self._sync_usage_real_time(
                user_id=user_id, feature_key=feature_key, user_plan=user_plan
            ),
            user={"id": user_id},
            feature_key=feature_key,
        )

    async def _sync_usage_real_time(
        self,
        user_id: str,
        feature_key: str,
        user_plan: PlanType,
    ) -> None:
        """Snapshot every feature that has usage, for the usage-history charts.

        Runs as a background task so it never blocks the request.
        """
        try:
            all_feature_usage = await self._collect_feature_usage(user_id, user_plan)
            if all_feature_usage:
                snapshot = UserUsageSnapshot(
                    user_id=user_id,
                    plan_type=user_plan,
                    features=all_feature_usage,
                )
                await UsageService.save_usage_snapshot(snapshot)

        except Exception as e:
            # Log error but don't raise - this shouldn't break the main request
            log.error(
                f"{LogTag.API} Real-time usage sync failed",
                user_id=user_id,
                feature_key=feature_key,
                error_type=type(e).__name__,
                error=str(e),
            )

    async def _collect_feature_usage(self, user_id: str, user_plan: PlanType) -> list[FeatureUsage]:
        """Collect feature usage data in parallel."""
        all_feature_usage = []

        # Collect all Redis keys to fetch in parallel
        redis_tasks = []
        feature_configs = []

        for check_feature_key in FEATURE_LIMITS:
            current_limits = get_limits_for_plan(check_feature_key, user_plan)

            for period in [RateLimitPeriod.DAY, RateLimitPeriod.MONTH]:
                # Unlimited periods (limit 0) are included too — their counters
                # are still incremented (see _check_and_increment) and feed the
                # usage charts; zero-usage rows are dropped below either way.
                limit = getattr(current_limits, period.value)

                redis_key = self._get_redis_key(user_id, check_feature_key, period)
                redis_tasks.append(self.redis.get(redis_key))
                feature_configs.append((check_feature_key, period, limit))

        # Fetch all Redis values in parallel
        if redis_tasks:
            usage_values = await asyncio.gather(*redis_tasks, return_exceptions=True)

            # Process results
            for i, (check_feature_key, period, limit) in enumerate(feature_configs):
                raw_usage = usage_values[i]
                if isinstance(raw_usage, Exception):
                    continue

                # Safe type conversion
                current_usage = 0
                if raw_usage is not None and not isinstance(raw_usage, Exception):
                    try:
                        current_usage = int(str(raw_usage)) if raw_usage else 0
                    except (ValueError, TypeError):
                        current_usage = 0

                if current_usage > 0:
                    reset_time = get_reset_time(period)
                    feature_usage = FeatureUsage(
                        feature_key=check_feature_key,
                        period=UsagePeriod(period.value),
                        used=current_usage,
                        limit=limit,
                        reset_time=reset_time,
                    )
                    all_feature_usage.append(feature_usage)

        return all_feature_usage


# Global rate limiter instance
tiered_limiter = TieredRateLimiter()


# `tiered_rate_limit` lives in app/decorators/rate_limiting.py. A second copy
# used to live here and drifted, resolving the caller by a kwarg named `user`
# — endpoints importing it silently skipped rate limiting.
