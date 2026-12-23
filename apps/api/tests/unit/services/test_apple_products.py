"""Where Pro is sold in the App Store, and what the catalogue then says."""

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from app.config.deployment import DeploymentKind, baseline_profile
from app.models.payment_models import PlanDuration, PlanResponse, PlanTier
from app.services.payments.apple import products
from app.services.payments.payment_service import _catalogue

NOW = datetime(2026, 12, 23, tzinfo=UTC)


def _plan(tier: PlanTier, duration: PlanDuration = PlanDuration.MONTHLY) -> PlanResponse:
    return PlanResponse(
        id=f"{tier}-{duration}",
        dodo_product_id="pdt",
        name=tier.value,
        plan_type=tier,
        amount=3000,
        currency="USD",
        duration=duration,
        is_active=True,
        created_at=NOW,
        updated_at=NOW,
    )


@pytest.mark.parametrize(
    ("kind", "app_id", "sold"),
    [
        (DeploymentKind.PRODUCTION, 67, True),
        (DeploymentKind.PRODUCTION, None, False),
        # Where a developer buys from the local test store.
        (DeploymentKind.DEVELOPMENT, 67, True),
        (DeploymentKind.SELFHOST, 67, False),
    ],
)
def test_pro_is_sold_through_apple_only_where_plans_gate_access_and_the_app_is_named(
    kind: DeploymentKind, app_id: int | None, sold: bool
) -> None:
    with (
        patch.object(type(products.settings), "deployment", baseline_profile(kind)),
        patch.object(products.settings, "APPLE_APP_ID", app_id),
    ):
        assert products.is_sold_through_apple() is sold


@pytest.mark.parametrize(
    ("sold", "monthly", "yearly"),
    [
        (True, "io.heygaia.gaiamobile.pro.monthly", "io.heygaia.gaiamobile.pro.yearly"),
        (False, None, None),
    ],
)
def test_the_catalogue_names_the_app_store_product_of_each_pro_plan_only(
    sold: bool, monthly: str | None, yearly: str | None
) -> None:
    plans = [
        _plan(PlanTier.FREE),
        _plan(PlanTier.PRO),
        _plan(PlanTier.PRO, PlanDuration.YEARLY),
        _plan(PlanTier.ENTERPRISE),
    ]
    with patch("app.services.payments.payment_service.is_sold_through_apple", return_value=sold):
        catalogue = _catalogue(plans)

    assert [(plan.id, plan.apple_product_id) for plan in catalogue] == [
        ("pro-monthly", monthly),
        ("pro-yearly", yearly),
        ("enterprise-monthly", None),
    ]
