"""Emails a guest who paid but never claimed the subscription, retried until the provider takes it."""

from arq import Retry

from app.constants.email import GUEST_CLAIM_EMAIL_RETRY_DELAY
from app.models.payment_models import SubscriptionStatus
from app.models.webhook_models import DodoSubscriptionMetadata
from app.services.email import send_guest_claim_email as send_email_to_guest
from app.services.payments.guest_claim_link import build_guest_claim_url
from app.services.payments.payment_service import payment_service
from app.services.payments.subscription_events import is_unclaimed_guest
from app.workers.task_envelope import RETRY_BACKOFF_BASE, ArqJobContext
from shared.py.wide_events import log


async def send_guest_claim_email(
    ctx: ArqJobContext, payment_id: str, subscription_id: str, attempt: int
) -> str:
    """Email the payer their claim link, unless they claimed or cancelled since they paid.

    Dodo is read at send time: it knows both, and it holds the payer's address, so none
    sits in the queue.
    """
    log.set(payment={"payment_id": payment_id, "subscription_id": subscription_id})
    try:
        subscription = await payment_service.retrieve_subscription(subscription_id)
        metadata = DodoSubscriptionMetadata.model_validate(subscription.metadata or {})
        if not is_unclaimed_guest(metadata):
            return "skipped: claimed"
        if subscription.status != SubscriptionStatus.ACTIVE.value:
            return f"skipped: {subscription.status}"
        await send_email_to_guest(
            subscription.customer.name,
            subscription.customer.email,
            claim_url=build_guest_claim_url(payment_id),
            payment_id=payment_id,
            attempt=attempt,
        )
    except Exception as e:
        # Broad on purpose: whatever Dodo or the mail provider raised, Retry re-raises it
        # and GUEST_CLAIM_EMAIL_MAX_TRIES bounds the chain.
        defer = GUEST_CLAIM_EMAIL_RETRY_DELAY * RETRY_BACKOFF_BASE ** (ctx.get("job_try", 1) - 1)
        log.warning(
            "guest_claim.email_retry",
            payment_id=payment_id,
            error=str(e),
            error_type=type(e).__name__,
            defer_seconds=defer.total_seconds(),
        )
        raise Retry(defer=defer) from e
    return f"sent {payment_id}"
