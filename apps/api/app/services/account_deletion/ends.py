"""What deleting this account ends, so the app and the email name only what the person has."""

from datetime import UTC, datetime

from app.constants.integrations import IntegrationStatus
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import UserIntegrationDocument
from app.models.payment_models import SubscriptionStatus
from app.schemas.account_deletion import DeletionEnds
from app.services.payments.dodo_cancel import CHARGEABLE_STATUSES


async def has_dodo_subscription(user_id: str) -> bool:
    """Whether Dodo could still charge the user, which asking for a deletion stops."""
    return any(
        subscription.status in CHARGEABLE_STATUSES
        for subscription in await subscription_repository.list_for_user(user_id)
    )


async def connected_apps(user_id: str) -> list[UserIntegrationDocument]:
    """Return every app the user connected, one whose access has lapsed included."""
    return [
        integration
        for integration in await user_integration_repository.list_for_user(user_id)
        if integration.status != IntegrationStatus.CREATED
    ]


async def deletion_ends(user_id: str) -> DeletionEnds:
    """Say what a deletion ends: what the account has now or, once it waits, what it had when it asked."""
    pro_until = await _paid_until(user_id)
    waiting = await account_deletion_repository.get(user_id)
    if waiting is not None:
        return DeletionEnds(
            subscription=waiting.had_subscription,
            pro_until=pro_until,
            apps=bool(waiting.connected_apps),
        )
    return DeletionEnds(
        subscription=await has_dodo_subscription(user_id),
        pro_until=pro_until,
        apps=bool(await connected_apps(user_id)),
    )


async def _paid_until(user_id: str) -> datetime | None:
    """Return when the days Dodo was paid for run out; None when none are left."""
    paid = [
        subscription.next_billing_date
        for subscription in await subscription_repository.list_for_user(user_id)
        if subscription.status is SubscriptionStatus.ACTIVE
        and subscription.next_billing_date is not None
        and subscription.next_billing_date > datetime.now(UTC)
    ]
    return max(paid, default=None)
