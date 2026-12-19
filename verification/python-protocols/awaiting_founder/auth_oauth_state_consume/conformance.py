"""Replay the OAuth-state model on the real validate_and_consume_oauth_state, one Redis command at a time.

Real: create_oauth_state, validate_and_consume_oauth_state and their Redis commands (fakeredis).
"""

from harness.interleave import ConformanceError, Scheduler, follow
from harness.stores import gated_redis
from harness.traces import Behaviour, Step

from app.constants.cache import STATE_KEY_PREFIX
from app.services.oauth.oauth_state_service import (
    create_oauth_state,
    validate_and_consume_oauth_state,
)

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
OPERATION = {"read": "redis.hgetall", "delete": "redis.delete"}
PHASE_GATE = {"read": "redis.hgetall", "delete": "redis.delete"}


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    async with gated_redis(scheduler) as redis:
        state = await create_oauth_state(USER_ID, "/integrations", "gmail")

        async def take(step: Step) -> None:
            tap = str(step.arguments[0])
            if step.action == "start":
                await scheduler.spawn(tap, validate_and_consume_oauth_state(state))
            else:
                await scheduler.step(tap, OPERATION[step.action])

        async def check(model: dict[str, object]) -> None:
            _expect(
                "stored", model["stored"], bool(await redis.exists(f"{STATE_KEY_PREFIX}:{state}"))
            )
            phases = model["phase"]
            assert isinstance(phases, dict)
            admitted = 0
            for tap, phase in phases.items():
                if phase == "done":
                    admitted += scheduler.outcome(tap) is not None
                elif phase != "idle":
                    _expect(f"{tap}'s next step", PHASE_GATE[str(phase)], scheduler.at(tap))
            _expect("admitted so far", model["admitted"], admitted)

        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
