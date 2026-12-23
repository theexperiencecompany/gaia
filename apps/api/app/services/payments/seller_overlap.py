"""Settle what someone owes two sellers, once a subscription starts or comes back."""

from app.constants.email import PAYING_TWICE_EMAIL_IDEMPOTENCY_KEY_TEMPLATE
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.outbox_models import SellerOverlap
from app.models.payment_models import Seller, SubscriptionStatus
from app.services.email import send_paying_twice_email
from app.services.payments.dodo_cancel import end_dodo_subscription
from app.utils.user_display import display_first_name


async def settle_seller_overlap(request: SellerOverlap) -> None:
    """End a web subscription on hold that Apple replaced; tell someone who pays both.

    A held one would charge again once its card works. An active one is the person's own to
    end: GAIA cannot know which they meant to keep. One already set to end needs no word.
    """
    subscriptions = await subscription_repository.list_for_user(request.user_id)
    active = {s.seller: s for s in subscriptions if s.status == SubscriptionStatus.ACTIVE}
    if Seller.APPLE not in active:
        return
    for subscription in subscriptions:
        if subscription.seller is Seller.DODO and subscription.status == SubscriptionStatus.ON_HOLD:
            await end_dodo_subscription(subscription)
    if Seller.DODO not in active or any(s.cancel_at_next_billing_date for s in active.values()):
        return
    user = await user_repository.get(request.user_id)
    if user is None or not user.email:
        return
    await send_paying_twice_email(
        user_name=display_first_name(user),
        user_email=user.email,
        user_id=request.user_id,
        idempotency_key=PAYING_TWICE_EMAIL_IDEMPOTENCY_KEY_TEMPLATE.format(
            dodo_id=active[Seller.DODO].seller_id, apple_id=active[Seller.APPLE].seller_id
        ),
    )
