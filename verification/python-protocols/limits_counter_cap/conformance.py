"""Replay the counter-cap model's behaviours on the real TieredRateLimiter, one Redis read at a time.

Real: TieredRateLimiter.check_and_increment, its snapshot, its WATCH/MULTI/EXEC commit (fakeredis).
Each GET parks at a gate where the model steps (the commit's EXEC runs straight after its GET, so
the model's commit is one step). Stubbed: the upsell/analytics side effects and the usage-chart sync.
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import fakeredis
from harness.interleave import ConformanceError, GatedRedis, Scheduler, follow
from harness.traces import Behaviour, Step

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
    get_reset_time,
)
from app.db.redis import redis_cache
from app.models.payment_models import PlanType

FEATURE = "verification_feature"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
LIMITS = TieredRateLimits(
    free=RateLimitConfig(day=2, month=1),
    pro=RateLimitConfig(day=2, month=1),
    info=FeatureInfo(title="Verification", description="Verification"),
)
MODULE = "app.api.v1.middleware.tiered_rate_limiter"


class _Redis(GatedRedis):
    """Gate every command except pipelines: the commit's WATCH..EXEC is atomic by design."""

    def pipeline(self, *args: object, **kwargs: object) -> object:
        return self._client.pipeline(*args, **kwargs)  # type: ignore[attr-defined]


async def replay(behaviour: Behaviour) -> None:
    """Drive the real limiter through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    limiter = TieredRateLimiter()
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)

    async def counter(period: RateLimitPeriod) -> int:
        raw = await client.get(limiter._get_redis_key(USER_ID, FEATURE, period))
        return int(raw) if raw else 0

    async def take(step: Step) -> None:
        req = str(step.arguments[0])
        if req not in scheduler._actors:
            await scheduler.spawn(
                req, limiter._check_and_increment(USER_ID, FEATURE, PlanType.FREE)
            )
        await scheduler.step(req, "redis.get")

    async def check(state: dict[str, object]) -> None:
        _expect("day", state["day"], await counter(RateLimitPeriod.DAY))
        _expect("month", state["month"], await counter(RateLimitPeriod.MONTH))
        phases, refused = state["phase"], state["refused_by"]
        assert isinstance(phases, dict) and isinstance(refused, dict)
        for req, phase in phases.items():
            if req not in scheduler._actors:
                continue
            if phase == "done":
                _expect(f"{req} finished", "finished", scheduler.at(req))
                outcome = scheduler.outcome(req)
                if refused[req]:
                    if not isinstance(outcome, RateLimitExceededException):
                        raise ConformanceError(
                            f"{req} model refused by {refused[req]}; real: {outcome!r}"
                        )
                    period = RateLimitPeriod.DAY if refused[req] == "day" else RateLimitPeriod.MONTH
                    _expect(f"{req}'s refusing window", get_reset_time(period), outcome.reset_time)
                elif isinstance(outcome, BaseException):
                    raise ConformanceError(f"{req} model passed; real: {outcome!r}")
            else:
                _expect(f"{req}'s next step", "redis.get", scheduler.at(req))

    with ExitStack() as stack:
        stack.enter_context(patch.object(redis_cache, "redis", _Redis(scheduler, client)))
        stack.enter_context(patch.dict(FEATURE_LIMITS, {FEATURE: LIMITS}))
        stack.enter_context(patch.object(TieredRateLimiter, "_sync_usage_real_time", AsyncMock()))
        stack.enter_context(
            patch(f"{MODULE}.spawn_logged_task", lambda _n, coro, **_k: coro.close())
        )
        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()
            await client.aclose()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
