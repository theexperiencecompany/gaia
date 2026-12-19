"""Repro: a workflow switched off while its batched trigger run is still queued runs anyway.

Events buffer under trigger_batch:<workflow> and a deferred job (the window: minutes for a poll
trigger, a day for per-email Gmail, hours when held for quiet hours) drains them. Switching the
workflow off (deactivate_workflow) unregisters its Composio triggers and flips `activated`, but
neither deletes the buffer nor cancels that job. When the job fires, only scheduled fires check
`activated` (the occurrence claim); an integration fire goes straight to the agent run.

Real: execute_workflow_by_id with the batch context the trigger stamps, drain_trigger_batch on
fakeredis. Stubbed at the suite's seams (_FirePatches): the agent run, which records that it ran.
Run: copy into apps/api/tests/unit/workers/ and `mise test:one` it.
"""

from contextlib import ExitStack
from unittest.mock import patch

import fakeredis
import pytest
from tests.unit.workers.test_workflow_tasks import (
    _FirePatches,
    _make_workflow,
    _no_real_analytics,  # noqa: F401 -- the suite's autouse fixtures, which this module repeats
    _onboarded_user,  # noqa: F401 -- autouse fixture, active only when imported here
)

from app.db.redis import redis_cache
from app.services.triggers.batching import TRIGGER_BATCH_KEY, drain_trigger_batch
from app.workers.tasks.workflow_tasks import execute_workflow_by_id

pytestmark = pytest.mark.unit


async def test_a_switched_off_workflow_still_runs_its_queued_batch() -> None:
    workflow = _make_workflow()
    workflow.activated = False  # the user switched it off after the events were buffered
    key = TRIGGER_BATCH_KEY.format(workflow_id=workflow.id)
    context = {"trigger_type": "integration", "trigger_batch_key": key}
    seams = _FirePatches(workflow)
    seams.drain = drain_trigger_batch
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    await redis.rpush(key, '{"id": "email-1"}')

    with ExitStack() as stack, patch.object(redis_cache, "redis", redis):
        seams.enter(stack)
        result = await execute_workflow_by_id({}, workflow.id, context)

    print(
        f"result: {result}; agent runs: {seams.chat.await_count}; workflow.activated: {workflow.activated}"
    )
    assert seams.chat.await_count == 0, (
        "REPRODUCED: the agent ran for a workflow that is switched off"
    )
