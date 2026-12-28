"""Pro bought through Apple: start a purchase, take one from a phone, take Apple's notifications.

Apple reports the same purchase twice, through the phone that made it and through its server,
usually within the same second. Both go to the one billing writer, so either may come first.
"""

import asyncio
from datetime import UTC, datetime
from functools import partial

from fastapi import HTTPException

from app.constants.log_tags import LogTag
from app.db.repositories.spent_apple_purchases import spent_apple_purchase_repository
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
    SubscriptionDocument,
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
    SubscriptionEventResult,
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


#: What a newly paid period starts with: a cancel, grace or change of plan was about the last one.
_PAID_ANEW = AppleRenewal(will_renew=True, next_product_id=None, grace_until=None)


def _require_sold() -> None:
    """Refuse everything Apple where Pro is not sold through it, as if the route did not exist."""
    if not is_sold_through_apple():
        raise HTTPException(404, "Pro is not sold in the app here")


async def prepare_purchase(user_id: str, billing_cycle: PlanDuration) -> PreparedApplePurchase:
    """Return what the phone needs to open Apple's sheet, unless the user already pays somewhere."""
    _require_sold()
    active = await subscription_repository.get_active_for_user(user_id)
    if active and not active.is_test_purchase:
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
        quantity=purchase.quantity,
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


async def _owner(purchase: ApplePurchase, row: SubscriptionDocument | None) -> str | None:
    """Return the GAIA user a purchase belongs to; None when the account it names is gone.

    Apple keeps one subscription per Apple Account, so buying again on a second GAIA account
    names that one. It moves there only once what the first account had is over.
    """
    if row is not None and not _starts_afresh(purchase, row):
        return row.user_id
    named = user_id_of(purchase.account_token) if purchase.account_token else None
    if named is not None and await user_repository.get(named) is not None:
        return named
    return row.user_id if row else None


def _starts_afresh(purchase: ApplePurchase, row: SubscriptionDocument) -> bool:
    """Whether purchase began after what the row held was over, reported or not."""
    if purchase.status is not SubscriptionStatus.ACTIVE:
        return False
    if row.status != SubscriptionStatus.ACTIVE:
        return True
    return row.next_billing_date is not None and row.next_billing_date <= purchase.period_start


def _is_new_period(purchase: ApplePurchase, row: SubscriptionDocument | None) -> bool:
    """Whether purchase is a later period than the row's: a phone may report it before Apple does."""
    return (
        row is not None
        and row.previous_billing_date is not None
        and row.previous_billing_date < purchase.period_start
    )


@unit_of_work
async def _apply(
    kind: SubscriptionEventKind,
    purchase: ApplePurchase,
    renewal: AppleRenewal | None,
    row: SubscriptionDocument | None,
    owner: str,
) -> SubscriptionEventResult:
    """Give the reading to the billing writer, first ending what a former owner still has open."""
    if purchase.quantity > 1:
        log.error(
            f"{LogTag.PAYMENT} Apple sold several seats at once; Pro went to one account",
            subscription_id=purchase.original_transaction_id,
            quantity=purchase.quantity,
            user_id=owner,
        )
    data = apple_snapshot(purchase, renewal, owner)
    if row is not None and row.user_id != owner and row.status == SubscriptionStatus.ACTIVE:
        await apply_subscription_event(
            SubscriptionEvent(
                kind=SubscriptionEventKind.EXPIRED,
                occurred_at=purchase.period_start,
                data=data,
            )
        )
    return await apply_subscription_event(
        SubscriptionEvent(
            kind=kind,
            occurred_at=purchase.signed_at,
            data=data,
        )
    )


async def _row_of(purchase: ApplePurchase) -> SubscriptionDocument | None:
    return await subscription_repository.get_by_seller_id(
        Seller.APPLE, purchase.original_transaction_id
    )


async def _is_spent(purchase: ApplePurchase) -> bool:
    """Whether an account since erased already had what this purchase paid for."""
    return await spent_apple_purchase_repository.is_spent(
        purchase.original_transaction_id, purchase.period_start
    )


@unit_of_work
async def _take_from_phone(user_id: str, purchase: ApplePurchase) -> str:
    """Write an active purchase nobody has spent, and return the account it belongs to."""
    await spent_apple_purchase_repository.lock(purchase.original_transaction_id)
    row = await _row_of(purchase)
    owner = await _owner(purchase, row) or user_id
    if purchase.status is SubscriptionStatus.ACTIVE and not await _is_spent(purchase):
        is_new_period = _is_new_period(purchase, row)
        kind = (
            SubscriptionEventKind.RENEWED
            if is_new_period and row is not None and row.status == SubscriptionStatus.ACTIVE
            else SubscriptionEventKind.ACTIVATED
        )
        await _apply(kind, purchase, _PAID_ANEW if is_new_period else None, row, owner)
    return owner


async def record_purchase(user_id: str, signed_transaction: str) -> ApplePurchaseResponse:
    """Take a purchase from the phone that made or restored it, and say what it did for user_id.

    A purchase that names no living account belongs to whoever's phone holds it, unless an erased
    account had it. Only an active one is written: a phone cannot see a grace period, so it
    must not end anything.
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

    owner = await _take_from_phone(user_id, purchase)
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
    await spent_apple_purchase_repository.lock(purchase.original_transaction_id)
    row = await _row_of(purchase)
    if await _is_spent(purchase):
        return _ignored(notification, "The account that had this purchase was erased")
    user_id = await _owner(purchase, row)
    if user_id is None:
        if purchase.status is SubscriptionStatus.CANCELLED:
            # No row can hold the refund, and a phone may still show the period as paid.
            await spent_apple_purchase_repository.spend(
                purchase.original_transaction_id, purchase.period_start
            )
        # Deleted accounts keep renewing with Apple until the buyer cancels there.
        log.warning(
            f"{LogTag.PAYMENT} Apple purchase belongs to no GAIA account",
            subscription_id=purchase.original_transaction_id,
        )
        return _ignored(notification, "No GAIA account behind this purchase")

    kind = _kind_of(notification, purchase)
    applied = await _apply(kind, purchase, notification.renewal, row, user_id)
    status, message = reply_for(applied.outcome, kind, purchase.signed_at)
    is_charge = (
        not purchase.is_test
        and notification.kind is not AppleNoticeKind.OTHER
        and purchase.status is SubscriptionStatus.ACTIVE
    )
    if is_charge:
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
