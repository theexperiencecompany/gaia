"""Two concurrent requests at the monthly cap: the refused one has already spent a daily use.

Run on the M4 from apps/api: uv run python <this file> (real TieredRateLimiter, fakeredis).
"""

import asyncio
import sys
from unittest.mock import AsyncMock, patch

import fakeredis

sys.path.insert(0, ".")
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.api.v1.middleware.tiered_rate_limiter import (
    RateLimitExceededException,
    TieredRateLimiter,
)
from app.config.rate_limits import (
    FEATURE_LIMITS,
    FeatureInfo,
    RateLimitConfig,
    RateLimitPeriod,
    TieredRateLimits,
)
from app.db.redis import redis_cache
from app.models.payment_models import PlanType

FEATURE, USER = "f", "6812f0b3c9a14e2b7d5a91cc"


async def main() -> None:
    limiter = TieredRateLimiter()
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    limits = TieredRateLimits(
        free=RateLimitConfig(day=2, month=1),
        pro=RateLimitConfig(day=2, month=1),
        info=FeatureInfo(title="f", description="f"),
    )
    with (
        patch.object(redis_cache, "redis", client),
        patch.dict(FEATURE_LIMITS, {FEATURE: limits}),
        patch.object(TieredRateLimiter, "_sync_usage_real_time", AsyncMock()),
        patch(
            "app.api.v1.middleware.tiered_rate_limiter.spawn_logged_task",
            lambda _n, c, **_k: c.close(),
        ),
    ):
        results = await asyncio.gather(
            *(limiter._check_and_increment(USER, FEATURE, PlanType.FREE, 1) for _ in range(2)),
            return_exceptions=True,
        )
        refused = sum(isinstance(r, RateLimitExceededException) for r in results)
        day = await client.get(limiter._get_redis_key(USER, FEATURE, RateLimitPeriod.DAY))
        month = await client.get(limiter._get_redis_key(USER, FEATURE, RateLimitPeriod.MONTH))
    print(f"passed={2 - refused} refused={refused} day_counter={day} month_counter={month}")
    print("REPRODUCED" if int(day) > 2 - refused else "not reproduced")


asyncio.run(main())
