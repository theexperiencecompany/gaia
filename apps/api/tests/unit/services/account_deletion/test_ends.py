"""Until when a leaving person has paid for Pro."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.models.payment_models import SubscriptionDocument, SubscriptionStatus
from app.services.account_deletion import ends

UID = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 12, 24, 9, tzinfo=UTC)
MOMENT = timedelta(microseconds=1)
DAY = timedelta(days=1)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("subscriptions", "until"),
    [
        ([], None),
        ([(SubscriptionStatus.ACTIVE, NOW + MOMENT)], NOW + MOMENT),
        ([(SubscriptionStatus.ACTIVE, NOW)], None),
        ([(SubscriptionStatus.ACTIVE, None)], None),
        ([(SubscriptionStatus.CANCELLED, NOW + DAY)], None),
        (
            [(SubscriptionStatus.ACTIVE, NOW + DAY), (SubscriptionStatus.ACTIVE, NOW + 9 * DAY)],
            NOW + 9 * DAY,
        ),
    ],
)
async def test_pro_lasts_to_the_latest_date_paid_for_and_not_past_it(
    subscriptions: list[tuple[SubscriptionStatus, datetime | None]], until: datetime | None
) -> None:
    held = [
        SubscriptionDocument(
            dodo_subscription_id=f"sub_{n}", user_id=UID, status=status, next_billing_date=paid
        )
        for n, (status, paid) in enumerate(subscriptions)
    ]
    with (
        patch.object(ends.subscription_repository, "list_for_user", AsyncMock(return_value=held)),
        patch.object(ends.account_deletion_repository, "get", AsyncMock(return_value=None)),
        patch.object(ends.user_integration_repository, "list_for_user", AsyncMock(return_value=[])),
        time_machine.travel(NOW, tick=False),
    ):
        assert (await ends.deletion_ends(UID)).pro_until == until
