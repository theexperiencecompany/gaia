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

_ITEM, _STARTED, _RECOVERIES = "item", "started", "recoveries"


def _key(conversation_id: str, task_id: str) -> str:
    return f"{EXECUTOR_RECOVERY_PREFIX}{conversation_id}:{task_id}"


async def remember_run(conversation_id: str, task_id: str, item: ExecutorRunItem) -> None:
    """Keep how to continue the run; a continuation replaces the item and keeps the rest."""
    key = _key(conversation_id, task_id)
    async with redis_cache.client.pipeline() as pipe:
        pipe.hset(key, _ITEM, json.dumps(item))
        pipe.expire(key, EXECUTOR_RECOVERY_TTL)
        await pipe.execute()


async def note_run_started(conversation_id: str, task_id: str) -> None:
    """Say the run's thread holds its task, so a continuation resumes it instead of sending the task again."""
    await redis_cache.client.hset(_key(conversation_id, task_id), mapping={_STARTED: "1"})


async def run_started(conversation_id: str, task_id: str) -> bool:
    """Return whether the run's thread took its task before the run was cut off."""
    return await redis_cache.client.hexists(_key(conversation_id, task_id), _STARTED)


async def forget_run(conversation_id: str, task_id: str) -> None:
    """Drop the record of a run that has an outcome."""
    await redis_cache.client.delete(_key(conversation_id, task_id))


async def take_lost_run(conversation_id: str, task_id: str) -> ExecutorRunItem | None:
    """Return how to continue a run whose process died; None when none was kept, or it took too many down.

    Each call counts as one recovery: a run that kills whatever process runs it must end.
    """
    key = _key(conversation_id, task_id)
    kept = await redis_cache.client.hget(key, _ITEM)
    if kept is None:
        return None
    recoveries = await redis_cache.client.hincrby(key, _RECOVERIES)
    if recoveries > MAX_EXECUTOR_RECOVERIES:
        await redis_cache.client.delete(key)
        return None
    item: ExecutorRunItem = cast(ExecutorRunItem, json.loads(kept))
    item["resumes"] = item.get("resumes", False) or await run_started(conversation_id, task_id)
    return item
