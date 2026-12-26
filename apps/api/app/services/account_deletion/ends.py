"""What deleting this account ends, so the app and the email name only what the person has."""

from app.constants.integrations import IntegrationStatus
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import UserIntegrationDocument
from app.schemas.account_deletion import DeletionEnds
from app.services.account_deletion.billing import (
    apple_still_charges,
    dodo_subscriptions,
    paid_until,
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
    pro_until = await paid_until(user_id)
    apple_subscription = await apple_still_charges(user_id)
    waiting = await account_deletion_repository.get(user_id)
    if waiting is not None:
        return DeletionEnds(
            subscription=waiting.had_subscription,
            pro_until=pro_until,
            apps=bool(waiting.connected_apps),
            apple_subscription=apple_subscription,
        )
    return DeletionEnds(
        subscription=bool(await dodo_subscriptions(user_id)),
        pro_until=pro_until,
        apps=bool(await connected_apps(user_id)),
        apple_subscription=apple_subscription,
    )
