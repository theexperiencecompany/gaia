"""Replacing a sold product in the plan catalogue, against real Postgres."""

from unittest.mock import AsyncMock, patch

import pytest
from scripts.payment_setup import reconcile_plan
from scripts.plan_catalogue import ProductPrice, build_plan_catalogue

from app.db.repositories.plans import plan_repository
from app.models.payment_models import PlanDocument

YEARLY = ProductPrice(product_id="yearly-id", amount=30000, currency="USD")


def _monthly(product_id: str) -> PlanDocument:
    price = ProductPrice(product_id=product_id, amount=3000, currency="USD")
    return build_plan_catalogue(price, YEARLY)[0]


async def _sold_products() -> dict[str | None, bool]:
    plans = await plan_repository.list_plans(active_only=False)
    return {plan.dodo_product_id: plan.is_active for plan in plans}


@pytest.mark.regression
@pytest.mark.usefixtures("pg_engine")
async def test_a_failed_replacement_leaves_the_old_product_on_sale() -> None:
    """Retiring the old plan without its replacement would leave nothing to buy."""
    await reconcile_plan(_monthly("old-id"), dry_run=False)

    with (
        patch.object(plan_repository, "create", AsyncMock(side_effect=RuntimeError("db down"))),
        pytest.raises(RuntimeError, match="db down"),
    ):
        await reconcile_plan(_monthly("new-id"), dry_run=False)

    assert await _sold_products() == {"old-id": True}


@pytest.mark.usefixtures("pg_engine")
async def test_a_replaced_product_is_retired_beside_the_new_one() -> None:
    await reconcile_plan(_monthly("old-id"), dry_run=False)

    await reconcile_plan(_monthly("new-id"), dry_run=False)

    assert await _sold_products() == {"old-id": False, "new-id": True}
