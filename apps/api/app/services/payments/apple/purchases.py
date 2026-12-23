"""Pro bought through Apple: start a purchase, take one from a phone, take Apple's notifications.

Apple reports the same purchase twice, through the phone that made it and through its server,
usually within the same second. Both go to the one billing writer, so either may come first.
"""

import asyncio
from datetime import UTC, datetime
from functools import partial

from fastapi import HTTPException

from app.constants.log_tags import LogTag
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.apple_purchase_models import (
    AppleNoticeKind,
    AppleNotification,
    ApplePurchase,
    ApplePurchaseOutcome,
    ApplePurchaseResponse,
    AppleRenewal,
    PreparedApplePurchase,
)
from app.models.payment_models import (
    PlanDuration,
    ProcessedWebhookUpdate,
    Seller,
    SubscriptionStatus,
)
from app.models.subscription_snapshot import SubscriptionSnapshot
from app.models.webhook_models import PaymentDeliveryResult, WebhookProcessingStatus
from app.services.payments.apple.account_token import account_token, user_id_of
from app.services.payments.apple.products import (
    APPLE_PLAN_OF_PRODUCT,
    APPLE_PRODUCT_IDS,
    is_sold_through_apple,
)
from app.services.payments.apple.signed_data import read_notification, read_purchase
from app.services.payments.charges import Charge, capture_payment_succeeded
from app.services.payments.plan_cache import invalidate_plan_cache
from app.services.payments.subscription_events import (
    SubscriptionEvent,
    SubscriptionEventKind,
    apply_subscription_event,
)
from app.services.payments.webhook_delivery import HandledDelivery, process_delivery, reply_for
from app.utils.email_utils import mask_email
from shared.py.wide_events import log

#: How Dodo names each billing cycle, which is what the stored rows and events use.
_INTERVAL = {PlanDuration.MONTHLY: "Month", PlanDuration.YEARLY: "Year"}

#: The kind of change each lapsed status is.
_LAPSED_KIND = {
    SubscriptionStatus.ON_HOLD: SubscriptionEventKind.ON_HOLD,
    SubscriptionStatus.EXPIRED: SubscriptionEventKind.EXPIRED,
    SubscriptionStatus.CANCELLED: SubscriptionEventKind.CANCELLED,
}


def _require_sold() -> None:
    """Refuse everything Apple where Pro is not sold through it, as if the route did not exist."""
    if not is_sold_through_apple():
        raise HTTPException(404, "Pro is not sold in the app here")


async def prepare_purchase(user_id: str, billing_cycle: PlanDuration) -> PreparedApplePurchase:
    """Return what the phone needs to open Apple's sheet, unless the user already pays somewhere."""
    _require_sold()
    if await subscription_repository.get_active_for_user(user_id):
        raise HTTPException(409, "Active subscription exists")
    return PreparedApplePurchase(
        product_id=APPLE_PRODUCT_IDS[billing_cycle], account_token=account_token(user_id)
    )


def apple_snapshot(
    purchase: ApplePurchase, renewal: AppleRenewal | None, user_id: str
) -> SubscriptionSnapshot:
    """Translate Apple's reading; without renewal, whether it renews is not reported."""
    cycle = APPLE_PLAN_OF_PRODUCT.get(purchase.product_id)
    if cycle is None:
        raise ValueError(f"Apple sold a product GAIA does not know: {purchase.product_id}")
    next_product = renewal.next_product_id if renewal else None
    return SubscriptionSnapshot(
        seller=Seller.APPLE,
        subscription_id=purchase.original_transaction_id,
        product_id=purchase.product_id,
        user_id=user_id,
        payer_email=None,
        customer_id=None,
        quantity=1,
        currency=purchase.currency,
        recurring_pre_tax_amount=None,
        price_amount=purchase.price_amount,
        payment_frequency_count=1,
        payment_frequency_interval=_INTERVAL[cycle],
        subscription_period_count=1,
        subscription_period_interval=_INTERVAL[cycle],
        next_billing_date=purchase.period_end,
        previous_billing_date=purchase.period_start,
        # A refund ends it now; only a live subscription can be set to end later.
        cancel_at_next_billing_date=None
        if renewal is None
        else not renewal.will_renew and purchase.status is SubscriptionStatus.ACTIVE,
        cancelled_at=None,
        discount_id=None,
        next_product_id=next_product if next_product != purchase.product_id else None,
        grace_until=renewal.grace_until if renewal else None,
        is_test=purchase.is_test,
    )


def _kind_of(notification: AppleNotification, purchase: ApplePurchase) -> SubscriptionEventKind:
    """Name the change a notification reports, by Apple's status first and its name second."""
    lapsed = _LAPSED_KIND.get(purchase.status)
    if lapsed is not None:
        return lapsed
    if notification.kind is AppleNoticeKind.SUBSCRIBED:
        return SubscriptionEventKind.ACTIVATED
    if notification.kind is AppleNoticeKind.RENEWED:
        return SubscriptionEventKind.RENEWED
    if notification.renewal is not None and not notification.renewal.will_renew:
        return SubscriptionEventKind.CANCELLED
    return SubscriptionEventKind.ACTIVATED


async def _owner(purchase: ApplePurchase) -> str | None:
    """Return the GAIA user a purchase already belongs to, or names; None when that account is gone."""
    row = await subscription_repository.get_by_seller_id(
        Seller.APPLE, purchase.original_transaction_id
    )
    if row is not None:
        return row.user_id
    named = user_id_of(purchase.account_token) if purchase.account_token else None
    if named is None or await user_repository.get(named) is None:
        return None
    return named


async def record_purchase(user_id: str, signed_transaction: str) -> ApplePurchaseResponse:
    """Take a purchase from the phone that made or restored it, and say what it did for user_id.

    A purchase that names no living account belongs to whoever's phone holds it. Only an active
    one is written: a phone cannot see a grace period, so it must not end anything.
    """
    _require_sold()
    purchase = await asyncio.to_thread(read_purchase, signed_transaction, datetime.now(UTC))
    log.set_ns(
        "payment",
        subscription_id=purchase.original_transaction_id,
        is_test_purchase=purchase.is_test,
    )
    if purchase.is_family_shared:
        return ApplePurchaseResponse(outcome=ApplePurchaseOutcome.NOT_ACTIVE)

    owner = await _owner(purchase) or user_id
    if purchase.status is SubscriptionStatus.ACTIVE:
        await apply_subscription_event(
            SubscriptionEvent(
                kind=SubscriptionEventKind.ACTIVATED,
                occurred_at=purchase.signed_at,
                data=apple_snapshot(purchase, None, owner),
            )
        )
    if owner != user_id:
        holder = await user_repository.get(owner)
        return ApplePurchaseResponse(
            outcome=ApplePurchaseOutcome.BELONGS_TO_OTHER_ACCOUNT,
            other_account=mask_email(holder.email) if holder else None,
        )
    if await subscription_repository.get_active_for_user(user_id) is None:
        return ApplePurchaseResponse(outcome=ApplePurchaseOutcome.NOT_ACTIVE)
    # A 402 may have cached the free tier again since the purchase was written.
    await invalidate_plan_cache(user_id)
    return ApplePurchaseResponse(outcome=ApplePurchaseOutcome.ACTIVE)


async def process_notification(signed_payload: str) -> PaymentDeliveryResult:
    """Process one App Store server notification exactly once.

    Raises AppleSignatureError when Apple did not sign it for this app, and
    AppleVerificationUnavailable when that cannot be told now.
    """
    _require_sold()
    notification = await asyncio.to_thread(read_notification, signed_payload)
    log.set(
        payment={
            "event_type": notification.event_type,
            "status": "processing",
            "webhook_id": notification.notification_id,
        }
    )
    return await process_delivery(
        notification.notification_id, notification.event_type, partial(_handle, notification)
    )


def _ignored(notification: AppleNotification, message: str) -> HandledDelivery:
    status = WebhookProcessingStatus.IGNORED
    return HandledDelivery(
        result=PaymentDeliveryResult(
            event_type=notification.event_type, status=status, message=message
        ),
        outcome=ProcessedWebhookUpdate(status=status, message=message),
        user_id=None,
    )


@unit_of_work
async def _handle(notification: AppleNotification) -> HandledDelivery:
    """Hand a claimed notification to the billing writer and keep what it was about."""
    purchase = notification.purchase
    if purchase is None or purchase.is_family_shared:
        return _ignored(notification, "Not about a purchase GAIA sells")
    user_id = await _owner(purchase)
    if user_id is None:
        # Deleted accounts keep renewing with Apple until the buyer cancels there.
        log.warning(
            f"{LogTag.PAYMENT} Apple purchase belongs to no GAIA account",
            subscription_id=purchase.original_transaction_id,
        )
        return _ignored(notification, "No GAIA account behind this purchase")

    kind = _kind_of(notification, purchase)
    applied = await apply_subscription_event(
        SubscriptionEvent(
            kind=kind,
            occurred_at=purchase.signed_at,
            data=apple_snapshot(purchase, notification.renewal, user_id),
        )
    )
    status, message = reply_for(applied.outcome, kind, purchase.signed_at)
    is_charge = (
        notification.kind is not AppleNoticeKind.OTHER
        and purchase.status is SubscriptionStatus.ACTIVE
    )
    if is_charge and not purchase.is_test:
        charge = Charge(
            seller=Seller.APPLE,
            user_id=user_id,
            payment_id=purchase.transaction_id,
            amount_minor=purchase.price_amount,
            currency=purchase.currency,
        )
        current_unit().after_commit(partial(capture_payment_succeeded, charge))
    return HandledDelivery(
        result=PaymentDeliveryResult(
            event_type=notification.event_type,
            status=status,
            message=message,
            subscription_id=purchase.original_transaction_id,
        ),
        outcome=ProcessedWebhookUpdate(
            status=status,
            message=message,
            payment_id=purchase.transaction_id if is_charge else None,
            subscription_id=purchase.original_transaction_id,
            user_id=user_id,
            amount_minor=purchase.price_amount if is_charge else None,
            currency=purchase.currency if is_charge else None,
            occurred_at=purchase.signed_at,
        ),
        user_id=user_id,
    )
