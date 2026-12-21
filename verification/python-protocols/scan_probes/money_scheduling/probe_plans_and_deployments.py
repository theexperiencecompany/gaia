"""Probe: plan and limit rules on a deployment that does not enforce them, and a missing plan stamp.

Rules payments.unenforced_deploy_is_pro, limits.unenforced_deploy_counts_only, limits.missing_plan_still_walls.
Real payment_service, tiered_limiter (Redis counters) and cost_budget; only the deployment profile is swapped
(a self-host one) and the plan lookup stubbed where a case needs a plan.
Run: copy into apps/api/tests/e2e/ and run under test-services.sh exec.
"""

from dataclasses import replace
from functools import partial
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest

from app.api.v1.middleware.tiered_rate_limiter import TieredRateLimiter, tiered_limiter
from app.config.rate_limits import get_limits_for_plan
from app.config.settings import settings
from app.constants.llm import FREE_DAILY_COST_BUDGET_USD
from app.models.llm_call_models import ModelCallSpend
from app.models.payment_models import PlanType
from app.services.cost_budget import (
    BudgetWall,
    get_budget_stop_reason,
    record_model_call_usage,
)
from app.services.payments.payment_service import DodoPaymentService, payment_service

pytestmark = pytest.mark.e2e
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
FEATURE = "trigger_workflow_executions"
ROOT = "root-req-1"


def _selfhost() -> PropertyMock:
    profile = replace(settings.deployment, enforces_plans=False, enforces_usage_limits=False)
    return PropertyMock(return_value=profile)


async def _used_today() -> int:
    free = get_limits_for_plan(FEATURE, PlanType.FREE)
    usage = await tiered_limiter._snapshot_usage(
        USER_ID, FEATURE, PlanType.FREE, free, enforce=False
    )
    return usage["day"].used


@pytest.mark.usefixtures("real_redis")
async def test_unenforced_deploy_every_user_is_pro_and_usage_is_counted_not_refused() -> None:
    free_day = get_limits_for_plan(FEATURE, PlanType.FREE).day
    with (
        patch.object(type(settings), "deployment", _selfhost()),
        patch.object(
            tiered_limiter,
            "check_and_increment",
            partial(TieredRateLimiter.check_and_increment, tiered_limiter),
        ),
    ):
        # The suite's fence stubs the instance method; the class function is the real one.
        status = await DodoPaymentService.get_user_subscription_status(payment_service, USER_ID)
        plan = await payment_service.get_cached_plan_type(USER_ID)
        refused = 0
        for _ in range(free_day + 3):
            try:
                await tiered_limiter.check_and_increment(USER_ID, FEATURE, PlanType.FREE)
            except Exception:
                refused += 1
        used = await _used_today()
        await record_model_call_usage(
            USER_ID,
            ModelCallSpend(cost=FREE_DAILY_COST_BUDGET_USD * 10),
            ROOT,
            charge_to_budget=True,
        )
        wall = await get_budget_stop_reason(USER_ID, PlanType.FREE, ROOT)
    print(
        f"\nplan_type={status.plan_type} has_subscription={status.has_subscription} cached_plan={plan}; "
        f"{free_day + 3} uses against a free cap of {free_day}: refused={refused}, counted={used}; "
        f"budget wall with 10x the free daily spend recorded: {wall.wall}"
    )
    assert status.plan_type is PlanType.PRO
    assert refused == 0
    assert used == free_day + 3
    assert wall.wall is None


@pytest.mark.usefixtures("real_redis")
async def test_enforced_deploy_missing_plan_stamp_still_walls_and_a_failed_lookup_fails_open() -> (
    None
):
    await record_model_call_usage(
        USER_ID, ModelCallSpend(cost=FREE_DAILY_COST_BUDGET_USD * 2), ROOT, charge_to_budget=True
    )
    with patch.object(
        payment_service, "get_cached_plan_type", AsyncMock(return_value=PlanType.FREE)
    ):
        walled = await get_budget_stop_reason(USER_ID, None, ROOT)
    with patch.object(
        payment_service, "get_cached_plan_type", AsyncMock(side_effect=RuntimeError("redis blip"))
    ):
        open_ = await get_budget_stop_reason(USER_ID, None, ROOT)
    print(
        f"\nno plan stamp, cached plan free, 2x daily spend: wall={walled.wall}; lookup failing: wall={open_.wall}"
    )
    assert walled.wall is BudgetWall.DAILY_USAGE
    assert open_.wall is None
