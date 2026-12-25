"""Who a person is to lifecycle email: someone with access, or someone who never paid."""

from app.constants.nurture import NurtureAudience
from app.db.repositories.subscriptions import subscription_repository
from app.decorators.entitlements import is_paid
from app.models.payment_models import SubscriptionStatus

#: A checkout that never took money; every other status follows a payment.
_NEVER_CHARGED = frozenset({SubscriptionStatus.PENDING, SubscriptionStatus.FAILED})


async def nurture_audience(user_id: str) -> NurtureAudience | None:
    """Return the user's audience as of now; None for someone who paid once and lapsed."""
    if await is_paid(user_id):
        return NurtureAudience.HAS_ACCESS
    subscriptions = await subscription_repository.list_for_user(user_id)
    if any(subscription.status not in _NEVER_CHARGED for subscription in subscriptions):
        return None
    return NurtureAudience.NEVER_PAID
