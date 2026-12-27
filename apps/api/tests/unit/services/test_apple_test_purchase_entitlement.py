"""A sandbox/test purchase never grants Pro on a production deployment."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config.deployment import DeploymentKind, baseline_profile
from app.config.settings import settings
from app.models.payment_models import SubscriptionDocument
from app.services.payments.payment_service import DodoPaymentService

pytestmark = pytest.mark.unit

_SERVICE = "app.services.payments.payment_service"
USER_ID = "507f1f77bcf86cd799439011"


def _test_purchase() -> MagicMock:
    purchase = MagicMock(spec=SubscriptionDocument)
    purchase.is_test_purchase = True
    return purchase


async def test_a_test_purchase_is_not_entitled_in_production() -> None:
    repo = MagicMock()
    repo.get_active_for_user = AsyncMock(return_value=_test_purchase())
    with (
        patch.object(type(settings), "deployment", baseline_profile(DeploymentKind.PRODUCTION)),
        patch(f"{_SERVICE}.subscription_repository", repo),
    ):
        subscription, other = await DodoPaymentService()._subscription_in_effect(USER_ID)

    assert (subscription, other) == (None, None)


async def test_a_test_purchase_still_counts_in_development() -> None:
    purchase = _test_purchase()
    repo = MagicMock()
    repo.get_active_for_user = AsyncMock(return_value=purchase)
    with (
        patch.object(type(settings), "deployment", baseline_profile(DeploymentKind.DEVELOPMENT)),
        patch(f"{_SERVICE}.subscription_repository", repo),
    ):
        subscription, other = await DodoPaymentService()._subscription_in_effect(USER_ID)

    assert subscription is purchase
    assert other is None
