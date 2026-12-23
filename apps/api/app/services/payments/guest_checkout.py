"""Checkout before an account: a visitor pays, then claims the subscription after signing up.

The claim token never leaves the visitor's browser except to claim; Dodo keeps only its
hash, in the checkout metadata it copies onto the subscription, so Dodo stays the one
record of what was paid and nothing local exists until the claim. A payer who lost that
browser claims from the link emailed to them (guest_claim_link).
"""

import asyncio
import hashlib
import hmac
import secrets

from dodopayments.types import Payment, Subscription
from fastapi import HTTPException

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.constants.payments import (
    GUEST_CLAIM_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    GUEST_CLAIM_LOCK_LEASE_SECONDS,
    GUEST_CLAIM_LOCK_MAX_HOLD_SECONDS,
    GUEST_CLAIM_LOCK_PREFIX,
    GUEST_CLAIM_LOCK_RENEW_SECONDS,
    GUEST_CLAIM_TOKEN_BYTES,
)
from app.db.repositories.subscriptions import subscription_repository
from app.models.payment_models import (
    GUEST_CHECKOUT_RETURN_PATH,
    CheckoutSource,
    GuestCheckoutResponse,
    PaymentVerificationResponse,
    PlanDuration,
)
from app.models.webhook_models import DodoPaymentData, DodoSubscriptionMetadata
from app.services.payments.guest_claim_link import payment_id_from_claim_token
from app.services.payments.payment_analytics import capture_payment_succeeded
from app.services.payments.payment_service import payment_service
from app.services.payments.plan_cache import invalidate_plan_cache
from app.utils.redis_lock import DistributedLock
from shared.py.wide_events import log

CLAIM_REFUSED = "This checkout cannot be claimed with that token"


def _claim_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def create_guest_checkout(
    billing_cycle: PlanDuration, source: CheckoutSource
) -> GuestCheckoutResponse:
    """Mint a Pro checkout for a visitor with no account; Dodo collects their email."""
    plan = await payment_service.get_pro_plan(billing_cycle)
    token = secrets.token_urlsafe(GUEST_CLAIM_TOKEN_BYTES)
    try:
        session = await payment_service.open_checkout_session(
            plan.dodo_product_id,
            return_path=GUEST_CHECKOUT_RETURN_PATH,
            customer=None,
            metadata={
                "product_id": plan.dodo_product_id,
                "guest_claim_hash": _claim_hash(token),
                "source": source.value,
            },
            discount_code=settings.PAYWALL_DISCOUNT_CODE,
        )
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Error creating guest checkout session",
            error=str(e),
            error_type=type(e).__name__,
        )
        raise HTTPException(502, "Checkout is unavailable right now") from e
    if not session.checkout_url:
        raise HTTPException(502, "Checkout is unavailable right now")
    return GuestCheckoutResponse(
        checkout_session_id=session.session_id,
        checkout_url=session.checkout_url,
        claim_token=token,
    )


async def claim_guest_checkout(
    user_id: str, checkout_session_id: str | None, claim_token: str
) -> PaymentVerificationResponse:
    """Attach a paid guest checkout to user_id once the token proves it is theirs.

    The paying browser sends its checkout session and token; the emailed link sends a
    signed token alone. Not paid yet answers payment_completed=False.
    """
    if checkout_session_id is None:
        payment = await _emailed_payment(user_id, claim_token)
    else:
        payment = await payment_service.settled_payment(checkout_session_id)
    if payment is None or not payment.subscription_id:
        return PaymentVerificationResponse(payment_completed=False, message="Checkout not paid yet")

    lock = DistributedLock(
        f"{GUEST_CLAIM_LOCK_PREFIX}{payment.subscription_id}",
        lease_seconds=GUEST_CLAIM_LOCK_LEASE_SECONDS,
        acquire_timeout_seconds=GUEST_CLAIM_LOCK_ACQUIRE_TIMEOUT_SECONDS,
        renew_seconds=GUEST_CLAIM_LOCK_RENEW_SECONDS,
        max_hold_seconds=GUEST_CLAIM_LOCK_MAX_HOLD_SECONDS,
    )
    async with lock.hold() as held:
        if not held:
            raise HTTPException(503, "This checkout is being claimed, try again in a moment")
        remote = await payment_service.retrieve_subscription(payment.subscription_id)
        if checkout_session_id is not None:
            _require_browser_token(user_id, remote, claim_token)
        return await _claim_subscription(user_id, payment, remote)


async def _emailed_payment(user_id: str, claim_token: str) -> Payment:
    payment_id = payment_id_from_claim_token(claim_token)
    if payment_id is None:
        log.audit("guest checkout claim refused", actor=user_id, reason="claim_link_invalid")
        raise HTTPException(403, CLAIM_REFUSED)
    return await payment_service.retrieve_payment(payment_id)


def _require_browser_token(user_id: str, remote: Subscription, claim_token: str) -> None:
    expected = DodoSubscriptionMetadata.model_validate(remote.metadata or {}).guest_claim_hash
    if not expected or not hmac.compare_digest(expected, _claim_hash(claim_token)):
        log.audit("guest checkout claim refused", actor=user_id, reason="claim_token_mismatch")
        raise HTTPException(403, CLAIM_REFUSED)


async def _claim_subscription(
    user_id: str, payment: Payment, remote: Subscription
) -> PaymentVerificationResponse:
    """Give a proven subscription its owner and activate it; the caller holds its claim lock.

    The owner is written into Dodo's metadata before activating, so renewals and cancels
    resolve it like any other subscription, and activation goes through the webhook's path.
    """
    metadata = DodoSubscriptionMetadata.model_validate(remote.metadata or {})
    if metadata.user_id and metadata.user_id != user_id:
        log.audit("guest checkout claim refused", actor=user_id, reason="already_claimed")
        raise HTTPException(409, "This checkout was already claimed by another account")

    current = await subscription_repository.get_latest_active_for_user(user_id)
    if current and current.dodo_subscription_id != remote.subscription_id:
        raise HTTPException(409, "This account already has an active subscription")

    if not metadata.user_id:
        remote = await asyncio.to_thread(
            payment_service.client.subscriptions.update,
            remote.subscription_id,
            metadata={**(remote.metadata or {}), "user_id": user_id},
        )
        log.audit(
            "guest checkout claimed",
            actor=user_id,
            resource=remote.subscription_id,
            provider="dodo",
        )

    activated = await payment_service.activate_verified_subscription(user_id, remote)
    if activated is None:
        return PaymentVerificationResponse(
            payment_completed=False, message="Subscription not active yet"
        )
    await invalidate_plan_cache(user_id)
    if current is None:
        # The webhook announced this charge before it had a user to count it for.
        paid = DodoPaymentData.model_validate(payment.model_dump(mode="json"))
        owner = DodoSubscriptionMetadata(user_id=user_id)
        await capture_payment_succeeded(paid.model_copy(update={"metadata": owner}))
    return PaymentVerificationResponse(
        payment_completed=True,
        subscription_id=activated.dodo_subscription_id,
        message="Payment completed",
    )
