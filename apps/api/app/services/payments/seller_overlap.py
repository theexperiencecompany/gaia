"""What selling Pro twice asks of GAIA: settle an overlap, and say when Apple's has ended."""

from app.constants.email import (
    APPLE_ENDED_EMAIL_IDEMPOTENCY_KEY_TEMPLATE,
    PAYING_TWICE_EMAIL_IDEMPOTENCY_KEY_TEMPLATE,
)
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.outbox_models import AppleEndedEmail, SellerOverlap
from app.models.payment_models import PlanDuration, Seller, SubscriptionStatus
from app.services.email import send_apple_ended_email, send_paying_twice_email
from app.services.payments.dodo_cancel import end_dodo_subscription
from app.services.payments.payment_service import payment_service
from app.utils.money import format_money
from app.utils.user_display import display_first_name


async def settle_seller_overlap(request: SellerOverlap) -> None:
    """End a web subscription on hold that Apple replaced; tell someone who pays both.

    A held one would charge again once its card works. An active one is the person's own to
    end: GAIA cannot know which they meant to keep. One already set to end needs no word.
    A test purchase replaces nothing: nobody pays for it.
    """
    subscriptions = [
        s
        for s in await subscription_repository.list_for_user(request.user_id)
        if not s.is_test_purchase
    ]
    active = {s.seller: s for s in subscriptions if s.status == SubscriptionStatus.ACTIVE}
    if Seller.APPLE not in active:
        return
    for subscription in subscriptions:
        if subscription.seller is Seller.DODO and subscription.status == SubscriptionStatus.ON_HOLD:
            await end_dodo_subscription(subscription)
    if Seller.DODO not in active or any(s.cancel_at_next_billing_date for s in active.values()):
        return
    user = await user_repository.get(request.user_id)
    if user is None or user.deletion is not None:
        return
    await send_paying_twice_email(
        user_name=display_first_name(user),
        user_email=user.email,
        user_id=request.user_id,
        idempotency_key=PAYING_TWICE_EMAIL_IDEMPOTENCY_KEY_TEMPLATE.format(
            dodo_id=active[Seller.DODO].seller_id, apple_id=active[Seller.APPLE].seller_id
        ),
    )


async def tell_apple_ended(request: AppleEndedEmail) -> None:
    """Mail the web price to someone whose Pro through Apple ended, unless they have Pro again."""
    current = await subscription_repository.get_active_for_user(request.user_id)
    if current and not current.is_test_purchase:
        return
    user = await user_repository.get(request.user_id)
    if user is None or user.deletion is not None:
        return
    plan = await payment_service.get_pro_plan(PlanDuration.MONTHLY)
    await send_apple_ended_email(
        user_name=display_first_name(user),
        user_email=user.email,
        user_id=request.user_id,
        price=format_money(plan.amount, plan.currency),
        idempotency_key=APPLE_ENDED_EMAIL_IDEMPOTENCY_KEY_TEMPLATE.format(
            subscription_id=request.subscription_id
        ),
    )
