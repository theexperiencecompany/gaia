"""Repro: a batched trigger run that fails has already deleted the events it was for.

A busy inbox's emails are buffered under trigger_batch:<workflow> and drained, read-and-delete, before
the run starts. When the run fails (a model error, the worker's timeout) the events are gone: no retry
and no later run sees them.

Real: execute_workflow_by_id, drain_trigger_batch / reschedule_if_refilled and their Redis commands
(fakeredis). Stubbed at their seams (the suite's _FirePatches): the run itself, which raises.
Run: copy into apps/api/tests/unit/workers/ and `mise test:one` it.
"""

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import fakeredis
import pytest
from tests.unit.workers.test_workflow_tasks import (
    _FirePatches,
    _make_workflow,
    _no_real_analytics,  # noqa: F401 -- the suite's autouse fixtures, which this module repeats
    _onboarded_user,  # noqa: F401 -- autouse fixture, active only when imported here
)

from app.db.redis import redis_cache
from app.services.triggers.batching import (
    TRIGGER_BATCH_KEY,
    drain_trigger_batch,
    reschedule_if_refilled,
)
from app.workers.tasks.workflow_tasks import execute_workflow_by_id

pytestmark = pytest.mark.unit


async def test_a_failed_batched_run_loses_its_events() -> None:
    workflow = _make_workflow()
    key = TRIGGER_BATCH_KEY.format(workflow_id=workflow.id)
    context = {"trigger_type": "integration", "trigger_batch_key": key}
    seams = _FirePatches(workflow)
    seams.drain = drain_trigger_batch
    seams.reschedule = reschedule_if_refilled
    seams.chat = AsyncMock(side_effect=RuntimeError("model unavailable"))
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    await redis.rpush(key, '{"id": "email-1"}', '{"id": "email-2"}')

    with ExitStack() as stack, patch.object(redis_cache, "redis", redis):
        seams.enter(stack)
        with pytest.raises(RuntimeError):
            await execute_workflow_by_id({}, workflow.id, context)
        left = await redis.lrange(key, 0, -1)
        print(f"after the failed run: events left in {key}: {left}")
        retried = await execute_workflow_by_id({}, workflow.id, context)
        print(f"the next drain of that batch: {retried}")

    assert left, "REPRODUCED: the run failed and the two buffered emails are gone"
