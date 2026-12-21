"""Replay the batch-window model on the real buffer_trigger_event, drain and reschedule_if_refilled.

Real: the three functions and their Redis commands (fakeredis). Stubbed at its seam: the ARQ enqueue,
as ARQ behaves: an id held by a queued or running job refuses a second enqueue (returns None).
"""

import json
from unittest.mock import patch

import fakeredis
from harness.interleave import ConformanceError, follow
from harness.traces import Behaviour, Step

from app.db.redis import redis_cache
from app.services.triggers.batching import (
    buffer_trigger_event,
    drain_trigger_batch,
    reschedule_if_refilled,
)

WORKFLOW = "wf_window"
KEY = f"trigger_batch:{WORKFLOW}"
WINDOW_ID = f"trigger_batch:{WORKFLOW}"


class _Arq:
    """The job ids ARQ currently holds, and how many enqueues each id accepted."""

    def __init__(self) -> None:
        self.held: set[str] = set()
        self.window_jobs = 0
        self.refill_jobs = 0

    async def enqueue(
        self, _pool: object, _function: str, *_args: object, **options: object
    ) -> object:
        job_id = options.get("_job_id")
        if job_id in self.held:
            return None
        if job_id is not None:
            self.held.add(str(job_id))
        if job_id == WINDOW_ID:
            self.window_jobs += 1
        else:
            self.refill_jobs += 1
        return object()


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    arq = _Arq()
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    try:
        with (
            patch.object(redis_cache, "redis", redis),
            patch("app.services.triggers.batching.enqueue_worker_job", arq.enqueue),
            patch("app.services.triggers.batching.RedisPoolManager.get_pool", return_value=None),
        ):

            async def take(step: Step) -> None:
                if step.action == "event":
                    ok = await buffer_trigger_event(
                        WORKFLOW, "u", {"id": str(step.arguments[0])}, 60, {}
                    )
                    if not ok:
                        raise ConformanceError("the event was refused")
                elif step.action == "start":
                    await drain_trigger_batch(KEY)
                else:
                    await reschedule_if_refilled(WORKFLOW, KEY, 60, {})
                    arq.held.discard(WINDOW_ID)  # ARQ frees the run's id once it returns

            async def check(state: dict[str, object]) -> None:
                real = [json.loads(raw)["id"] for raw in await redis.lrange(KEY, 0, -1)]
                held = WINDOW_ID in arq.held
                checks = (
                    ("buffer", state["buffer"], real),
                    ("window job held", state["window"] != "none", held),
                    ("refill jobs", state["refill_jobs"], arq.refill_jobs),
                )
                for what, model, actual in checks:
                    if model != actual:
                        raise ConformanceError(
                            f"{what}: model has {model!r}, the real code has {actual!r}"
                        )

            await follow(behaviour, take, check)
    finally:
        await redis.aclose()
