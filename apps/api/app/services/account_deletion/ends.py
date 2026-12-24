"""What deleting this account ends, so the app and the email name only what the person has."""

from app.constants.integrations import IntegrationStatus
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import UserIntegrationDocument
from app.schemas.account_deletion import DeletionEnds
from app.services.payments.dodo_cancel import CHARGEABLE_STATUSES


async def has_dodo_subscription(user_id: str) -> bool:
    """Whether Dodo could still charge the user, which asking for a deletion ends."""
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
    waiting = await account_deletion_repository.get(user_id)
    if waiting is not None:
        return DeletionEnds(
            subscription=waiting.ended_subscription, apps=bool(waiting.connected_apps)
        )
    return DeletionEnds(
        subscription=await has_dodo_subscription(user_id),
        apps=bool(await connected_apps(user_id)),
    )
