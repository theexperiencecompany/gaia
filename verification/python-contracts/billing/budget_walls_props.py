"""Cost walls: the daily, monthly and heads-up predicates, apps/api/app/services/cost_budget.py:377-402.

Rules: a run is let through one cent short of the daily budget and stopped at it; the monthly wall
and its heads-up apply to Pro only; the heads-up band sits strictly below the wall (a user is never
told "heads up" and walled at the same spend).
Why: the wall is the only bound on LLM cost per user, and the chat endpoint's 429 and the agent
middleware decide with these same predicates (decorators/rate_limiting.py:439,455).
"""

from pathlib import Path
import sys

from crosshair.core import realize

# cost_budget imports the payment service, which boots settings: hermetic env first.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401  # isort: skip

from app.config.rate_limits import get_daily_cost_budget_usd
from app.constants.llm import PRO_MONTHLY_COST_BUDGET_USD
from app.models.payment_models import PlanType
from app.services.cost_budget import (
    is_daily_budget_exhausted,
    is_monthly_budget_exhausted,
    is_monthly_heads_up_due,
)


def daily_wall_is_exact(offset_cents: int, plan: PlanType) -> None:
    """Check spend one cent below the daily budget passes and spend at or above it stops."""
    assert -500 <= offset_cents <= 500
    budget = get_daily_cost_budget_usd(plan)
    spent = round(budget + realize(offset_cents) / 100, 2)
    assert is_daily_budget_exhausted(spent, plan) == (spent >= budget)
    assert not is_daily_budget_exhausted(round(budget - 0.01, 2), plan)
    assert is_daily_budget_exhausted(budget, plan)


def monthly_wall_is_pro_only_and_below_heads_up(offset_cents: int, plan: PlanType) -> None:
    """Check free has no monthly wall or heads-up, and Pro's heads-up band never overlaps its wall."""
    assert -5000 <= offset_cents <= 5000
    spent = round(PRO_MONTHLY_COST_BUDGET_USD + realize(offset_cents) / 100, 2)
    if plan is not PlanType.PRO:
        assert not is_monthly_budget_exhausted(spent, plan)
        assert not is_monthly_heads_up_due(spent, plan)
    else:
        assert is_monthly_budget_exhausted(spent, plan) == (spent >= PRO_MONTHLY_COST_BUDGET_USD)
        assert not (
            is_monthly_budget_exhausted(spent, plan) and is_monthly_heads_up_due(spent, plan)
        )
