"""Entry point for reporting a message a user should have received and did not."""

from __future__ import annotations

import asyncio

from app.constants.delivery_alerts import (
    DELIVERY_FAILURE_QUEUE_TIMEOUT_SECONDS,
    RECORD_DELIVERY_FAILURE_TASK,
)
from app.schemas.delivery_failures import DeliveryFailure
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


async def queue_delivery_failure(failure: DeliveryFailure) -> None:
    """Queue failure for Slack alerting; raises if it could not be queued in time.

    Bounded here, not by callers, so no caller can wait on a stalled Redis.
    """

    async def _enqueue() -> None:
        pool = await RedisPoolManager.get_pool()
        await enqueue_worker_job(pool, RECORD_DELIVERY_FAILURE_TASK, failure.model_dump_json())

    await asyncio.wait_for(_enqueue(), timeout=DELIVERY_FAILURE_QUEUE_TIMEOUT_SECONDS)
