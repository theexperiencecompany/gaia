"""One seller webhook delivery, handled exactly once whoever sent it.

The claim, the handler's writes and the outcome record are one transaction: a replay or racing
duplicate is turned away at the claim, and a delivery that fails, is deferred or is abandoned
(or a process that dies mid-way) commits nothing, so the seller's redelivery is a clean run.
Side effects run only once it committed.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import ValidationError

from app.constants.log_tags import LogTag
from app.constants.payments import SUBSCRIPTION_UNCHANGED_MESSAGE, WEBHOOK_ROW_WAIT_MAX
from app.db.repositories.processed_webhooks import processed_webhook_repository
from app.db.unit_of_work import AfterCommitError, current_unit, unit_of_work
from app.models.payment_models import ProcessedWebhookUpdate
from app.models.webhook_models import PaymentDeliveryResult, WebhookProcessingStatus
from app.services.account_fs import schedule_account_sync
from app.services.payments.subscription_events import (
    SubscriptionEventKind,
    SubscriptionEventOutcome,
)
from shared.py.wide_events import log

#: The outcomes a later delivery may still land: their claim is not kept.
RETRYABLE_STATUSES = frozenset(
    {
        WebhookProcessingStatus.FAILED,
        WebhookProcessingStatus.DEFERRED,
        WebhookProcessingStatus.ABANDONED,
    }
)

# The message is the only thing distinguishing what a delivery did in a seller's
# dashboard and in GAIA's own webhook log.
SUBSCRIPTION_APPLIED_MESSAGES: dict[SubscriptionEventKind, str] = {
    SubscriptionEventKind.ACTIVATED: "Subscription activated",
    SubscriptionEventKind.RENEWED: "Subscription renewed",
    SubscriptionEventKind.CANCELLED: "Subscription cancelled",
    SubscriptionEventKind.EXPIRED: "Subscription expired",
    SubscriptionEventKind.FAILED: "Subscription failed",
    SubscriptionEventKind.ON_HOLD: "Subscription on hold",
    SubscriptionEventKind.PLAN_CHANGED: "Subscription plan changed",
    SubscriptionEventKind.CANCEL_WITHDRAWN: "Scheduled cancel withdrawn",
}


@dataclass(frozen=True)
class HandledDelivery:
    """What a handler did with a claimed delivery, and what its claim keeps."""

    result: PaymentDeliveryResult
    outcome: ProcessedWebhookUpdate
    #: Whose workspace projection of the plan the delivery made stale.
    user_id: str | None


async def process_delivery(
    delivery_id: str, event_type: str, handle: Callable[[], Awaitable[HandledDelivery]]
) -> PaymentDeliveryResult:
    """Run handle for a delivery id at most once, and say what the seller is owed."""
    # every attempt of process() resets it first, so this value is never read
    result: PaymentDeliveryResult | None = None  # pragma: no mutate

    @unit_of_work
    async def process() -> PaymentDeliveryResult:
        nonlocal result
        result = None
        if not await processed_webhook_repository.claim(delivery_id, event_type=event_type):
            log.info(
                f"{LogTag.PAYMENT} Webhook already processed, skipping",
                webhook_id=delivery_id,
            )
            return PaymentDeliveryResult(
                event_type=event_type,
                status=WebhookProcessingStatus.IGNORED,
                message="Webhook already processed",
            )
        handled = await handle()
        result = handled.result
        _log_undelivered(result, delivery_id)
        if result.status in RETRYABLE_STATUSES:
            # Nothing of this delivery may stay, the claim included, or the retry is refused.
            current_unit().discard()
            return result
        await processed_webhook_repository.record_outcome(delivery_id, handled.outcome)
        if result.status == WebhookProcessingStatus.PROCESSED and handled.user_id:
            _sync_account_after_commit(handled.user_id)
        return result

    try:
        return await process()

    except AfterCommitError:
        # Committed: the outcome stands and each failed effect was logged by the unit.
        if result is None:
            raise
        return result
    except (ValidationError, ValueError) as e:
        # The body itself is the problem: it will not validate any better
        # on the retry the seller would send for a failure.
        log.error(
            f"{LogTag.PAYMENT} Webhook payload rejected; abandoning the delivery",
            error=str(e),
            error_type=type(e).__name__,
            webhook_id=delivery_id,
        )
        return PaymentDeliveryResult(
            event_type=event_type,
            status=WebhookProcessingStatus.ABANDONED,
            message=f"Invalid payload: {e!s}",
        )
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Webhook processing failed",
            error=str(e),
            error_type=type(e).__name__,
        )
        return PaymentDeliveryResult(
            event_type=event_type,
            status=WebhookProcessingStatus.FAILED,
            message=f"Processing error: {e!s}",
        )


def _log_undelivered(result: PaymentDeliveryResult, delivery_id: str) -> None:
    """Record a delivery that did not land at the level that gets it looked at."""
    match result.status:
        case WebhookProcessingStatus.FAILED:
            # Recording the outcome would end the delivery's life (the seller stops resending,
            # manual redelivery refused as replay) though the state change never landed.
            log.error(
                f"{LogTag.PAYMENT} Webhook handler did not complete; nothing kept for the retry",
                webhook_id=delivery_id,
                event_type=result.event_type,
                failure_reason=result.message,
            )
        case WebhookProcessingStatus.DEFERRED:
            log.warning(
                f"{LogTag.PAYMENT} Webhook arrived before its subscription was activated; nothing kept for the redelivery",
                webhook_id=delivery_id,
                event_type=result.event_type,
            )
        case WebhookProcessingStatus.ABANDONED:
            # No retry can land this one: ack so the seller stops redelivering, but keep no
            # claim, so a human can redeliver by hand once the cause is fixed.
            log.error(
                f"{LogTag.PAYMENT} Webhook abandoned; nothing kept for a manual redelivery",
                webhook_id=delivery_id,
                event_type=result.event_type,
                failure_reason=result.message,
            )
        # Named so the type checker sees every status handled.
        case WebhookProcessingStatus.PROCESSED:  # pragma: no mutate
            pass
        case WebhookProcessingStatus.IGNORED:  # pragma: no mutate
            pass


def _sync_account_after_commit(user_id: str) -> None:
    """Keep the workspace's account and subscription projection honest after a billing change."""

    async def sync() -> None:
        schedule_account_sync(user_id)

    current_unit().after_commit(sync)


def reply_for(
    outcome: SubscriptionEventOutcome, kind: SubscriptionEventKind, occurred_at: datetime
) -> tuple[WebhookProcessingStatus, str]:
    """Return what the delivery is owed for what the billing writer did.

    A missing row is the one outcome whose answer depends on time: the activation is a
    separate delivery with its own retries, so a lifecycle event that beat it is asked to come
    back, but only for as long as the activation could plausibly still be on its way.
    """
    match outcome:
        case SubscriptionEventOutcome.CREATED:
            return WebhookProcessingStatus.PROCESSED, "Subscription activated"
        case SubscriptionEventOutcome.APPLIED:
            return WebhookProcessingStatus.PROCESSED, SUBSCRIPTION_APPLIED_MESSAGES[kind]
        case SubscriptionEventOutcome.UNCHANGED:
            return WebhookProcessingStatus.PROCESSED, SUBSCRIPTION_UNCHANGED_MESSAGE
        case SubscriptionEventOutcome.STALE:
            return WebhookProcessingStatus.IGNORED, "Stale event"
        case SubscriptionEventOutcome.NO_OWNER:
            return WebhookProcessingStatus.ABANDONED, "User not found"
        case SubscriptionEventOutcome.NO_ROW:
            if datetime.now(UTC) - occurred_at > WEBHOOK_ROW_WAIT_MAX:
                return WebhookProcessingStatus.ABANDONED, "Subscription not found"
            return WebhookProcessingStatus.DEFERRED, "Subscription not activated yet"
