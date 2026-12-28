"""What it takes to go on with an executor run whose process died, kept from before its first step.

A stopping process hands its runs on itself; one that is killed cannot. So every run writes
down here how to continue it, and the conversation sweep, finding work no process runs, queues
the same continuation a stopping process would have. Forgotten once the run has an outcome.
"""

import json
from typing import cast

from app.constants.cache import (
    EXECUTOR_RECOVERY_PREFIX,
    EXECUTOR_RECOVERY_TTL,
    MAX_EXECUTOR_RECOVERIES,
)
from app.db.redis import redis_cache
from app.models.agent_config import ExecutorRunItem

_ITEM, _RECOVERIES = "item", "recoveries"


def _key(conversation_id: str, task_id: str) -> str:
    return f"{EXECUTOR_RECOVERY_PREFIX}{conversation_id}:{task_id}"


async def remember_run(conversation_id: str, task_id: str, item: ExecutorRunItem) -> None:
    """Keep how to continue the run; a continuation replaces the item and keeps the rest."""
    key = _key(conversation_id, task_id)
    async with redis_cache.client.pipeline() as pipe:
        pipe.hset(key, _ITEM, json.dumps(item))
        pipe.expire(key, EXECUTOR_RECOVERY_TTL)
        await pipe.execute()


async def forget_run(conversation_id: str, task_id: str) -> None:
    """Drop the record of a run that has an outcome."""
    await redis_cache.client.delete(_key(conversation_id, task_id))


async def lost_run(conversation_id: str, task_id: str) -> ExecutorRunItem | None:
    """Return how to continue a run whose process died; None when none was kept, or it took too many down."""
    key = _key(conversation_id, task_id)
    kept = await redis_cache.client.hgetall(key)
    if _ITEM not in kept:
        return None
    # Equivalent under mutation: a default of 1 is still below the limit of 2.
    recoveries = int(kept.get(_RECOVERIES, 0))  # pragma: no mutate
    if recoveries >= MAX_EXECUTOR_RECOVERIES:
        await redis_cache.client.delete(key)
        return None
    return cast(ExecutorRunItem, json.loads(kept[_ITEM]))


async def count_recovery(conversation_id: str, task_id: str) -> None:
    """Count one continuation of a lost run: a run that kills whatever process runs it must end."""
    key = _key(conversation_id, task_id)
    async with redis_cache.client.pipeline() as pipe:
        pipe.hincrby(key, _RECOVERIES)
        pipe.expire(key, EXECUTOR_RECOVERY_TTL)
        await pipe.execute()
