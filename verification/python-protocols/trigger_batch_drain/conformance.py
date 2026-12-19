"""Replay the batch model's behaviours on the real buffer_batch_event and drain_trigger_batch.

Real: both functions and their Redis commands (fakeredis; the drain MULTI/EXEC included).
Stubbed at its seam: the ARQ enqueue (the drain job's scheduling is not this model's subject).
"""

import json
from unittest.mock import AsyncMock, patch

import fakeredis
from harness.interleave import ConformanceError, follow
from harness.traces import Behaviour, Step

from app.db.redis import redis_cache
from app.services.triggers.batching import (
    BatchDrainJob,
    buffer_batch_event,
    drain_trigger_batch,
)

KEY = "trigger_batch:wf_conformance"
DRAIN = BatchDrainJob(function="execute_workflow_by_id", args=("wf",), job_id=KEY)


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    taken: list[str] = []
    delivered: list[str] = []
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    try:
        with (
            patch.object(redis_cache, "redis", redis),
            patch(
                "app.services.triggers.batching.enqueue_worker_job", AsyncMock(return_value=None)
            ),
            patch("app.services.triggers.batching.RedisPoolManager.get_pool", AsyncMock()),
        ):

            async def take(step: Step) -> None:
                nonlocal taken, delivered
                if step.action == "push":
                    event = str(step.arguments[0])
                    buffered = await buffer_batch_event(KEY, {"id": event}, 60, DRAIN, {})
                    if not buffered:
                        raise ConformanceError(f"push {event} was refused")
                elif step.action == "drain":
                    events = await drain_trigger_batch(KEY)
                    taken += [str(e["id"]) for e in events or []]
                else:
                    delivered += taken
                    taken = []

            async def check(state: dict[str, object]) -> None:
                real = [json.loads(raw)["id"] for raw in await redis.lrange(KEY, 0, -1)]
                for what, model, actual in (
                    ("buffer", state["buffer"], real),
                    ("taken", state["taken"], taken),
                    ("delivered", state["delivered"], delivered),
                ):
                    if model != actual:
                        raise ConformanceError(
                            f"{what}: model has {model!r}, the real code has {actual!r}"
                        )

            await follow(behaviour, take, check)
    finally:
        await redis.aclose()
