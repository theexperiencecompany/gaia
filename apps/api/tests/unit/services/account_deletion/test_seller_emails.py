"""Neither email about paying two sellers, or about Apple ending, reaches someone deleting their account."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.models.outbox_models import AppleEndedEmail, SellerOverlap
from app.models.payment_models import SubscriptionDocument, SubscriptionStatus
from app.models.user_models import AccountDeletionState, UserDocument
from app.services.payments import seller_overlap

UID = "507f1f77bcf86cd799439011"
STAYING = UserDocument(id=UID, email="mira@example.com", name="Mira")
LEAVING = STAYING.model_copy(
    update={"deletion": AccountDeletionState(erase_after=datetime(2027, 1, 7, tzinfo=UTC))}
)
BOTH = [
    SubscriptionDocument(
        dodo_subscription_id="sub_1", user_id=UID, status=SubscriptionStatus.ACTIVE
    ),
    SubscriptionDocument(
        apple_original_transaction_id="2000000001", user_id=UID, status=SubscriptionStatus.ACTIVE
    ),
]

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("user", "told"), [(STAYING, 1), (LEAVING, 0)])
async def test_a_leaving_person_gets_neither_email(user: UserDocument, told: int) -> None:
    with (
        patch.object(seller_overlap.user_repository, "get", AsyncMock(return_value=user)),
        patch.object(
            seller_overlap.subscription_repository, "list_for_user", AsyncMock(return_value=BOTH)
        ),
        patch.object(
            seller_overlap.subscription_repository,
            "get_active_for_user",
            AsyncMock(return_value=None),
        ),
        patch.object(seller_overlap.payment_service, "get_pro_plan", AsyncMock()),
        patch.object(seller_overlap, "format_money", return_value="$20"),
        patch.object(seller_overlap, "send_paying_twice_email", AsyncMock()) as twice,
        patch.object(seller_overlap, "send_apple_ended_email", AsyncMock()) as ended,
    ):
        await seller_overlap.settle_seller_overlap(SellerOverlap(user_id=UID))
        await seller_overlap.tell_apple_ended(
            AppleEndedEmail(user_id=UID, subscription_id="2000000001")
        )
    assert (twice.await_count, ended.await_count) == (told, told)
