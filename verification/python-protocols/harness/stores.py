"""The shared stores a replay's actors meet in: an in-memory Redis behind the app's redis_cache."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import patch

import fakeredis
from harness.interleave import GatedRedis, Scheduler

from app.db.redis import redis_cache


@asynccontextmanager
async def gated_redis(scheduler: Scheduler) -> AsyncIterator[fakeredis.aioredis.FakeRedis]:
    """Back the app's redis_cache with a fresh fakeredis whose commands park at the scheduler.

    Yields the raw client, which reads the store without parking (the replay's observer).
    """
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch.object(redis_cache, "redis", GatedRedis(scheduler, client)):
        try:
            yield client
        finally:
            await client.aclose()
