"""Replay the budget model on the real enforce_token_budget, one Redis command at a time.

Real: enforce_token_budget and its INCR / EXPIRE commands (fakeredis). The budget is shrunk to
2 calls per token and a per-minute cap far above it.
"""

from harness.interleave import ConformanceError, Scheduler, follow
from harness.stores import gated_redis
from harness.traces import Behaviour, Step

from app.services.sandbox.token_budget import TokenBudget, enforce_token_budget
from app.utils.errors import AppError

RUN_ID = "run-1"
BUDGET = TokenBudget(
    key_prefix="sandbox_execute",
    max_calls=2,
    max_per_minute=1000,
    window_seconds=3600,
    exhausted_message="total",
    exhausted_fix="",
    rate_message="rate",
    rate_fix="",
)
OPERATION = {
    "incr_total": "redis.incr",
    "expire_total": "redis.expire",
    "incr_rate": "redis.incr",
    "expire_rate": "redis.expire",
}


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    async with gated_redis(scheduler) as redis:
        total_key = f"{BUDGET.key_prefix}:calls:{RUN_ID}"

        async def take(step: Step) -> None:
            tap = str(step.arguments[0])
            if step.action == "start":
                await scheduler.spawn(tap, enforce_token_budget(BUDGET, RUN_ID))
            else:
                await scheduler.step(tap, OPERATION[step.action])

        async def check(model: dict[str, object]) -> None:
            _expect("total", model["total"], int(await redis.get(total_key) or 0))
            _expect("total_ttl", model["total_ttl"], await redis.ttl(total_key) > 0)
            phases = model["phase"]
            assert isinstance(phases, dict)
            passed = 0
            for tap, phase in phases.items():
                if phase == "done":
                    outcome = scheduler.outcome(tap)
                    if outcome is not None:
                        raise ConformanceError(f"{tap} should have passed, ended with {outcome!r}")
                    passed += 1
                elif phase == "refused":
                    if not isinstance(scheduler.outcome(tap), AppError):
                        raise ConformanceError(f"{tap} should have been refused")
                elif phase != "idle":
                    _expect(f"{tap}'s next step", OPERATION[str(phase)], scheduler.at(tap))
            _expect("passed", model["passed"], passed)

        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
