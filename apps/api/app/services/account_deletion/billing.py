"""What a leaving person still pays, and who could charge them: Dodo, which GAIA can stop, or Apple."""

from datetime import UTC, datetime

from app.db.repositories.subscriptions import subscription_repository
from app.models.payment_models import Seller, SubscriptionDocument, SubscriptionStatus
from app.services.payments.dodo_cancel import CHARGEABLE_STATUSES


async def dodo_subscriptions(user_id: str) -> list[SubscriptionDocument]:
    """Return the user's subscriptions Dodo could still charge for."""
    return [s for s in await _chargeable(user_id) if s.seller is Seller.DODO]


async def apple_still_charges(user_id: str) -> bool:
    """Whether Apple renews a subscription of the user's, which only they can cancel."""
    return any(
        s.seller is Seller.APPLE and not s.cancel_at_next_billing_date and not s.is_test_purchase
        for s in await _chargeable(user_id)
    )


async def paid_until(user_id: str) -> datetime | None:
    """Return when the days Dodo was paid for run out; None when none are left."""
    paid = [
        subscription.next_billing_date
        for subscription in await dodo_subscriptions(user_id)
        if subscription.status is SubscriptionStatus.ACTIVE
        and subscription.next_billing_date is not None
        and subscription.next_billing_date > datetime.now(UTC)
    ]
    return max(paid, default=None)


async def _chargeable(user_id: str) -> list[SubscriptionDocument]:
    return [
        subscription
        for subscription in await subscription_repository.list_for_user(user_id)
        if subscription.status in CHARGEABLE_STATUSES
    ]
