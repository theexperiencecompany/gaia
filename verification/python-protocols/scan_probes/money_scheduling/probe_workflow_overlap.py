"""Probe: a fire refused because its workflow's conversation holds live work.

Rules workflows.overlap_refused_before_spend and workflows.overlap_recorded_as_skipped.
Real _execute_workflow_fire, real batch buffer and run-quota counter (Redis). Stubbed at their seams:
the row read, the owner, the gates before admission, the admission itself (raises the overlap), the
skipped-run writer (recorded) and the re-arm.
Run: copy into apps/api/tests/e2e/ and run under test-services.sh exec.
"""

from functools import partial
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.middleware.tiered_rate_limiter import TieredRateLimiter, tiered_limiter
from app.config.rate_limits import get_limits_for_plan
from app.db.redis import redis_cache
from app.models.payment_models import PlanType
from app.models.workflow_execution_models import RunEndReason
from app.services.triggers.batching import TRIGGER_BATCH_KEY
from app.services.workflow.execution_service import WorkflowFireOverlapped
from app.workers.tasks import workflow_tasks

pytestmark = pytest.mark.e2e
WORKFLOW_ID = "wf-probe-overlap"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
_MOD = "app.workers.tasks.workflow_tasks"


async def _runs_used() -> int:
    limits = get_limits_for_plan(workflow_tasks._RUN_FEATURE, PlanType.FREE)
    usage = await tiered_limiter._snapshot_usage(
        USER_ID, workflow_tasks._RUN_FEATURE, PlanType.FREE, limits, enforce=False
    )
    return usage["day"].used


@pytest.mark.usefixtures("real_redis")
async def test_overlapped_fire_spends_nothing_keeps_its_events_and_is_recorded_skipped() -> None:
    workflow = MagicMock(user_id=USER_ID, steps=[], system_workflow_key=None, id=WORKFLOW_ID)
    batch_key = TRIGGER_BATCH_KEY.format(workflow_id=WORKFLOW_ID)
    await redis_cache.redis.rpush(batch_key, '{"id": "e1"}')
    overlap = WorkflowFireOverlapped(
        user_id=USER_ID, conversation_id="conv-1", holder="task-7", awaiting_approval=False
    )
    skipped, failures = AsyncMock(), MagicMock()
    with (
        patch.object(
            tiered_limiter,
            "check_and_increment",
            partial(TieredRateLimiter.check_and_increment, tiered_limiter),
        ),
        patch(f"{_MOD}.workflow_scheduler.get_task", AsyncMock(return_value=workflow)),
        patch(f"{_MOD}.require_owner", AsyncMock(return_value=MagicMock())),
        patch(f"{_MOD}._skip_unpaid_fire", AsyncMock(return_value=None)),
        patch(f"{_MOD}._skip_dormant_owner_fire", AsyncMock(return_value=None)),
        patch(f"{_MOD}._admit_fire", AsyncMock(return_value=None)),
        patch(f"{_MOD}._skip_asking_fire", AsyncMock(return_value=None)),
        patch(f"{_MOD}._admit_fire_to_conversation", AsyncMock(side_effect=overlap)),
        patch(f"{_MOD}._rearm_quietly", AsyncMock()),
        patch(f"{_MOD}.record_skipped_execution", skipped),
        patch(f"{_MOD}._count_scheduled_fire", failures),
        patch(
            "app.decorators.rate_limiting.payment_service.get_cached_plan_type",
            AsyncMock(return_value=PlanType.FREE),
        ),
        patch(
            "app.services.cost_budget.payment_service.get_cached_plan_type",
            AsyncMock(return_value=PlanType.FREE),
        ),
    ):
        before = await _runs_used()
        outcome = await workflow_tasks._execute_workflow_fire(
            WORKFLOW_ID, {"trigger_type": "integration", "trigger_batch_key": batch_key}, None
        )
        after = await _runs_used()
    buffered = await redis_cache.redis.llen(batch_key)
    reasons = [call.kwargs["end_reason"] for call in skipped.await_args_list]
    print(
        f"\noutcome={outcome!r}; runs used {before}->{after}; events still buffered={buffered}; "
        f"skipped runs recorded={reasons}; failure counts={failures.call_args_list}"
    )
    assert after == before
    assert buffered == 1
    assert reasons == [RunEndReason.OVERLAPPED]
    assert not failures.call_args_list
