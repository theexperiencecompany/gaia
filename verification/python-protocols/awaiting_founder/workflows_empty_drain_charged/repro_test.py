"""Repro: a batch-drain run that finds the batch already taken charges the owner a workflow run.

Rule triggers.empty_drain_not_charged (workflow_tasks.py:2122 charges, :2125 drains). A second job on one
buffer (a quiet-hours hold job and the window job both target trigger_batch:<workflow>) finds it empty.

Real _execute_workflow_fire, real drain_trigger_batch (Redis), real enforce_tiered_limit and
enforce_cost_budget (Redis counters). Stubbed at their seams: the scheduler's row read, the owner
lookup, the gates before admission, and the plan lookup (FREE).
Run: copy into apps/api/tests/e2e/ and run it under test-services.sh exec with pytest -s.
"""

from functools import partial
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.middleware.tiered_rate_limiter import TieredRateLimiter, tiered_limiter
from app.config.rate_limits import get_limits_for_plan
from app.db.redis import redis_cache
from app.models.payment_models import PlanType
from app.services.triggers.batching import TRIGGER_BATCH_KEY
from app.workers.tasks import workflow_tasks

pytestmark = pytest.mark.e2e
WORKFLOW_ID = "wf-probe-1"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
_MOD = "app.workers.tasks.workflow_tasks"


async def _runs_used() -> int:
    limits = get_limits_for_plan(workflow_tasks._RUN_FEATURE, PlanType.FREE)
    usage = await tiered_limiter._snapshot_usage(
        USER_ID, workflow_tasks._RUN_FEATURE, PlanType.FREE, limits, enforce=False
    )
    return usage["day"].used


@pytest.mark.usefixtures("real_redis")
async def test_empty_drain_run_is_charged() -> None:
    workflow = MagicMock(user_id=USER_ID, steps=[], system_workflow_key=None, id=WORKFLOW_ID)
    batch_key = TRIGGER_BATCH_KEY.format(workflow_id=WORKFLOW_ID)
    context = {"trigger_type": "integration", "trigger_batch_key": batch_key}
    # An earlier drain run already took the list: this run's job finds it empty.
    assert await redis_cache.redis.llen(batch_key) == 0
    with (
        # The suite's fence stubs the limiter out; this probe needs the real counter.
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
        patch(f"{_MOD}._admit_fire_to_conversation", AsyncMock(return_value=None)),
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
        outcome = await workflow_tasks._execute_workflow_fire(WORKFLOW_ID, dict(context), None)
        after = await _runs_used()
    print(f"\nrun -> {outcome!r}; workflow runs used today: {before} before, {after} after")
    assert outcome.endswith("trigger batch empty")
    assert after == before, "the empty drain run was charged a workflow run"
