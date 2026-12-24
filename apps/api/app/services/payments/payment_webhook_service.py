"""Payment webhook service for the Dodo Payments integration."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from functools import partial

from pydantic import ValidationError
from standardwebhooks.webhooks import Webhook

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.constants.payments import SUBSCRIPTION_UNCHANGED_MESSAGE, WEBHOOK_ROW_WAIT_MAX
from app.db.repositories.processed_webhooks import processed_webhook_repository
from app.db.unit_of_work import AfterCommitError, UnitOfWork, current_unit, unit_of_work
from app.models.payment_models import ProcessedWebhookUpdate
from app.models.webhook_models import (
    PAYMENT_EVENT_PREFIX,
    DodoPaymentData,
    DodoWebhookEvent,
    DodoWebhookEventType,
    DodoWebhookLogFields,
    DodoWebhookPayload,
    DodoWebhookProcessingResult,
    WebhookProcessingStatus,
)
from app.services.account_fs import schedule_account_sync
from app.services.analytics_service import capture
from app.services.payments.dodo_snapshot import dodo_snapshot
from app.services.payments.revenue_properties import payment_revenue_properties
from app.services.payments.subscription_events import (
    SubscriptionEvent,
    SubscriptionEventKind,
    SubscriptionEventOutcome,
    apply_subscription_event,
)
from app.utils.money import to_major_units
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import PaymentFailed, PaymentSucceeded
from shared.py.wide_events import log

WebhookHandler = Callable[[DodoWebhookEvent], Awaitable[DodoWebhookProcessingResult]]

# The subscription events GAIA acts on, and what each one reports.
SUBSCRIPTION_EVENT_KINDS: dict[DodoWebhookEventType, SubscriptionEventKind] = {
    DodoWebhookEventType.SUBSCRIPTION_ACTIVE: SubscriptionEventKind.ACTIVATED,
    DodoWebhookEventType.SUBSCRIPTION_RENEWED: SubscriptionEventKind.RENEWED,
    DodoWebhookEventType.SUBSCRIPTION_CANCELLED: SubscriptionEventKind.CANCELLED,
    DodoWebhookEventType.SUBSCRIPTION_EXPIRED: SubscriptionEventKind.EXPIRED,
    DodoWebhookEventType.SUBSCRIPTION_FAILED: SubscriptionEventKind.FAILED,
    DodoWebhookEventType.SUBSCRIPTION_ON_HOLD: SubscriptionEventKind.ON_HOLD,
    DodoWebhookEventType.SUBSCRIPTION_PLAN_CHANGED: SubscriptionEventKind.PLAN_CHANGED,
    DodoWebhookEventType.SUBSCRIPTION_REACTIVATED: SubscriptionEventKind.CANCEL_WITHDRAWN,
}

# The message is the only thing distinguishing what a delivery did in Dodo's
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


#: The outcomes a later delivery may still land: their claim is not kept.
RETRYABLE_STATUSES = frozenset(
    {
        WebhookProcessingStatus.FAILED,
        WebhookProcessingStatus.DEFERRED,
        WebhookProcessingStatus.ABANDONED,
    }
)


def _outcome_of(
    result: DodoWebhookProcessingResult, event: DodoWebhookEvent
) -> ProcessedWebhookUpdate:
    """Build what a delivery's claim keeps: the handler's result plus the billing facts the event carried.

    The amount and currency belong to payment events only; a subscription event carries the
    plan's price, which the subscriptions row already holds.
    """
    fields = DodoWebhookLogFields.model_validate(event.data)
    is_payment = event.type.startswith(PAYMENT_EVENT_PREFIX)
    return ProcessedWebhookUpdate(
        status=result.status,
        message=result.message,
        payment_id=result.payment_id,
        subscription_id=result.subscription_id,
        user_id=fields.metadata.user_id,
        amount_minor=fields.total_amount if is_payment else None,
        currency=fields.currency if is_payment else None,
        error_code=fields.error_code,
        occurred_at=event.occurred_at,
    )


class PaymentWebhookService:
    """Clean service for handling Dodo payment webhooks."""

    def __init__(self) -> None:
        self.webhook_secret = settings.DODO_WEBHOOK_PAYMENTS_SECRET
        # Initialize Standard Webhooks verifier
        if self.webhook_secret:
            try:
                # The secret should be base64 encoded for Standard Webhooks
                self.webhook_verifier = Webhook(self.webhook_secret)
            except Exception as e:
                log.error(
                    f"{LogTag.PAYMENT} Failed to initialize webhook verifier",
                    error=str(e),
                    error_type=type(e).__name__,
                )
                self.webhook_verifier = None
        else:
            self.webhook_verifier = None

        self.handlers: dict[DodoWebhookEventType, WebhookHandler] = {
            DodoWebhookEventType.PAYMENT_SUCCEEDED: self._handle_payment_succeeded,
            DodoWebhookEventType.PAYMENT_FAILED: self._handle_payment_failed,
            DodoWebhookEventType.PAYMENT_PROCESSING: self._handle_payment_processing,
            DodoWebhookEventType.PAYMENT_CANCELLED: self._handle_payment_cancelled,
            **dict.fromkeys(SUBSCRIPTION_EVENT_KINDS, self._handle_subscription_event),
        }

    def verify_webhook_signature(self, payload: str, headers: dict[str, str]) -> bool:
        """
        Verify webhook signature using Standard Webhooks library.

        Args:
            payload: The raw JSON payload as string
            headers: Dictionary of headers from the webhook request
        """
        if not self.webhook_verifier:
            log.error(f"{LogTag.PAYMENT} No webhook verifier configured - rejecting webhook")
            return False

        try:
            log.info(
                f"{LogTag.PAYMENT} Verifying webhook signature using Standard Webhooks library"
            )

            # The Standard Webhooks library expects headers in the correct format
            # Convert headers to the expected format (lowercase with dashes)
            webhook_headers = {}
            for key, value in headers.items():
                # Convert header names to the expected format
                if key.lower() == "webhook-id":
                    webhook_headers["webhook-id"] = value
                elif key.lower() == "webhook-timestamp":
                    webhook_headers["webhook-timestamp"] = value
                elif key.lower() == "webhook-signature":
                    webhook_headers["webhook-signature"] = value

            # Verify using Standard Webhooks library
            self.webhook_verifier.verify(payload.encode("utf-8"), webhook_headers)

            log.info(f"{LogTag.PAYMENT} Webhook signature verification successful!")
            return True

        except Exception as e:
            log.warning(
                f"{LogTag.PAYMENT} Webhook signature verification failed",
                error=str(e),
                error_type=type(e).__name__,
            )
            return False

    async def process_webhook(
        self, webhook_data: DodoWebhookPayload, webhook_id: str
    ) -> DodoWebhookProcessingResult:
        """Process a Dodo payment webhook exactly once.

        The claim, the handler's writes and the outcome record are one transaction: a
        replay or racing duplicate is turned away at the claim, and a delivery that fails,
        is deferred or is abandoned (or a process that dies mid-way) commits nothing, so
        Dodo's redelivery is a clean run. Side effects run only once it committed.
        """
        event_type_raw = str(webhook_data.get("type", "unknown"))
        # every attempt of process() resets it first, so this value is never read
        result: DodoWebhookProcessingResult | None = None  # pragma: no mutate

        @unit_of_work
        async def process() -> DodoWebhookProcessingResult:
            nonlocal result
            result = None
            if not await processed_webhook_repository.claim(webhook_id, event_type=event_type_raw):
                log.info(
                    f"{LogTag.PAYMENT} Webhook already processed, skipping",
                    webhook_id=webhook_id,
                )
                return DodoWebhookProcessingResult(
                    event_type=event_type_raw,
                    status=WebhookProcessingStatus.IGNORED,
                    message="Webhook already processed",
                )
            result, event = await self._handle_claimed(webhook_data, webhook_id, event_type_raw)
            if result.status in RETRYABLE_STATUSES:
                # Nothing of this delivery may stay, the claim included, or the retry is refused.
                current_unit().discard()
                return result
            await processed_webhook_repository.record_outcome(
                webhook_id, _outcome_of(result, event)
            )
            if result.status == WebhookProcessingStatus.PROCESSED:
                self._sync_account_after_commit(current_unit(), webhook_data)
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
            # on the retry Dodo would send for a failure.
            log.error(
                f"{LogTag.PAYMENT} Webhook payload rejected; abandoning the delivery",
                error=str(e),
                error_type=type(e).__name__,
                webhook_id=webhook_id,
            )
            return DodoWebhookProcessingResult(
                event_type=event_type_raw,
                status=WebhookProcessingStatus.ABANDONED,
                message=f"Invalid payload: {e!s}",
            )
        except Exception as e:
            log.error(
                f"{LogTag.PAYMENT} Webhook processing failed",
                error=str(e),
                error_type=type(e).__name__,
            )
            return DodoWebhookProcessingResult(
                event_type=event_type_raw,
                status=WebhookProcessingStatus.FAILED,
                message=f"Processing error: {e!s}",
            )

    async def _handle_claimed(
        self, webhook_data: DodoWebhookPayload, webhook_id: str, event_type_raw: str
    ) -> tuple[DodoWebhookProcessingResult, DodoWebhookEvent]:
        """Run the handler for a claimed delivery and log what it owes Dodo; return the result with the event it answered."""
        payload_data = DodoWebhookLogFields.model_validate(webhook_data.get("data", {}))
        log.set(
            payment={
                "event_type": event_type_raw,
                "status": "processing",
                "webhook_id": webhook_id,
                "customer_id": payload_data.customer.customer_id or payload_data.customer_id,
                "amount_cents": payload_data.total_amount,
                "currency": payload_data.currency,
            }
        )
        event = DodoWebhookEvent.model_validate(webhook_data)
        handler = self._handler_for(event.type, webhook_id)
        if not handler:
            return (
                DodoWebhookProcessingResult(
                    event_type=event.type,
                    status=WebhookProcessingStatus.IGNORED,
                    message=f"No handler for {event.type}",
                ),
                event,
            )

        result = await handler(event)
        log.info(f"{LogTag.PAYMENT} Webhook processed", type=event.type, status=result.status)
        match result.status:
            case WebhookProcessingStatus.FAILED:
                # Recording the outcome would end the delivery's life (Dodo stops resending,
                # manual redelivery refused as replay) though the state change never landed.
                log.error(
                    f"{LogTag.PAYMENT} Webhook handler did not complete; nothing kept for the retry",
                    webhook_id=webhook_id,
                    event_type=event.type,
                    failure_reason=result.message,
                )
            case WebhookProcessingStatus.DEFERRED:
                log.warning(
                    f"{LogTag.PAYMENT} Webhook arrived before its subscription was activated; nothing kept for Dodo's redelivery",
                    webhook_id=webhook_id,
                    event_type=event.type,
                )
            case WebhookProcessingStatus.ABANDONED:
                # No retry can land this one: ack so Dodo stops redelivering, but keep no
                # claim, so a human can redeliver by hand once the cause is fixed.
                log.error(
                    f"{LogTag.PAYMENT} Webhook abandoned; nothing kept for a manual redelivery",
                    webhook_id=webhook_id,
                    event_type=event.type,
                    failure_reason=result.message,
                )
            case WebhookProcessingStatus.PROCESSED | WebhookProcessingStatus.IGNORED:
                pass
        return result, event

    @staticmethod
    def _sync_account_after_commit(uow: UnitOfWork, webhook_data: DodoWebhookPayload) -> None:
        """Keep the workspace's account and subscription projection honest after a billing change."""
        webhook_user_id = DodoWebhookLogFields.model_validate(webhook_data["data"]).metadata.user_id
        if not webhook_user_id:
            return

        async def sync() -> None:
            schedule_account_sync(webhook_user_id)

        uow.after_commit(sync)

    def _handler_for(self, event_type: str, webhook_id: str) -> WebhookHandler | None:
        """Return the handler for this type, if GAIA acts on it.

        Resolved through the enum so an event type Dodo added since is
        acknowledged and ignored — not rejected as a validation error the
        sender keeps retrying.
        """
        try:
            known = DodoWebhookEventType(event_type)
        except ValueError:
            log.warning(
                f"{LogTag.PAYMENT} Unlisted Dodo event type acknowledged and ignored",
                event_type=event_type,
                webhook_id=webhook_id,
            )
            return None
        return self.handlers.get(known)

    async def _capture_payment(
        self, event_type: type[PaymentSucceeded | PaymentFailed], payment_data: DodoPaymentData
    ) -> None:
        """Capture a payment against the GAIA user who made it.

        A webhook has no authenticated request, so the id comes off the payment's
        own metadata. Without a valid one the event is not sent (an anonymous
        payment would split the person's funnel) and the gap is logged.
        """
        raw_user_id = payment_data.metadata.user_id
        try:
            user_id = UserId(str(raw_user_id))
        except ValueError:
            log.warning(
                f"{LogTag.PAYMENT} Payment carries no valid GAIA user id; analytics not captured",
                failure_reason="unattributable_payment",
                analytics_event=event_type.event,
                payment_id=payment_data.payment_id,
            )
            return

        revenue = payment_revenue_properties(payment_data)
        capture(
            user_id,
            event_type(
                payment_id=payment_data.payment_id,
                amount=float(to_major_units(payment_data.total_amount, payment_data.currency)),
                currency=payment_data.currency,
                amount_charged_pre_tax=revenue.amount_charged_pre_tax,
                currency_charged=revenue.currency_charged,
                amount_usd_pre_tax=revenue.amount_usd_pre_tax,
            ),
        )

    # Payment event handlers
    @unit_of_work
    async def _handle_payment_succeeded(
        self, event: DodoWebhookEvent
    ) -> DodoWebhookProcessingResult:
        """Handle successful payment - just log, subscription activation handles the rest."""
        payment_data = event.get_payment_data()
        if not payment_data:
            raise ValueError("Invalid payment data")

        log.info(f"{LogTag.PAYMENT} Payment succeeded", payment_id=payment_data.payment_id)

        current_unit().after_commit(partial(self._capture_payment, PaymentSucceeded, payment_data))

        return DodoWebhookProcessingResult(
            event_type=event.type,
            status=WebhookProcessingStatus.PROCESSED,
            message="Payment success logged",
            payment_id=payment_data.payment_id,
            subscription_id=payment_data.subscription_id,
        )

    @unit_of_work
    async def _handle_payment_failed(self, event: DodoWebhookEvent) -> DodoWebhookProcessingResult:
        payment_data = event.get_payment_data()
        if not payment_data:
            raise ValueError("Invalid payment data")

        log.warning(f"{LogTag.PAYMENT} Payment failed", payment_id=payment_data.payment_id)

        current_unit().after_commit(partial(self._capture_payment, PaymentFailed, payment_data))

        return DodoWebhookProcessingResult(
            event_type=event.type,
            status=WebhookProcessingStatus.PROCESSED,
            message="Payment failure logged",
            payment_id=payment_data.payment_id,
            subscription_id=payment_data.subscription_id,
        )

    async def _handle_payment_processing(
        self, event: DodoWebhookEvent
    ) -> DodoWebhookProcessingResult:
        """Handle payment processing status."""
        payment_data = event.get_payment_data()
        if not payment_data:
            raise ValueError("Invalid payment data")

        return DodoWebhookProcessingResult(
            event_type=event.type,
            status=WebhookProcessingStatus.PROCESSED,
            message="Payment processing noted",
            payment_id=payment_data.payment_id,
            subscription_id=payment_data.subscription_id,
        )

    async def _handle_payment_cancelled(
        self, event: DodoWebhookEvent
    ) -> DodoWebhookProcessingResult:
        payment_data = event.get_payment_data()
        if not payment_data:
            raise ValueError("Invalid payment data")

        return DodoWebhookProcessingResult(
            event_type=event.type,
            status=WebhookProcessingStatus.PROCESSED,
            message="Payment cancellation noted",
            payment_id=payment_data.payment_id,
            subscription_id=payment_data.subscription_id,
        )

    # Subscription event handlers
    async def _handle_subscription_event(
        self, event: DodoWebhookEvent
    ) -> DodoWebhookProcessingResult:
        """Parse the payload and hand it to the reducer; it owns every write."""
        sub_data = event.get_subscription_data()
        if not sub_data:
            raise ValueError("Invalid subscription data")

        kind = SUBSCRIPTION_EVENT_KINDS[DodoWebhookEventType(event.type)]
        applied = await apply_subscription_event(
            SubscriptionEvent(
                kind=kind, occurred_at=event.occurred_at, data=dodo_snapshot(sub_data)
            )
        )
        status, message = self._reply_for(applied.outcome, event, kind)
        return DodoWebhookProcessingResult(
            event_type=event.type,
            status=status,
            message=message,
            subscription_id=sub_data.subscription_id,
        )

    @staticmethod
    def _reply_for(
        outcome: SubscriptionEventOutcome, event: DodoWebhookEvent, kind: SubscriptionEventKind
    ) -> tuple[WebhookProcessingStatus, str]:
        """Return what the delivery is owed for what the reducer did.

        A missing row is the one outcome whose answer depends on time:
        subscription.active is a separate delivery with its own retries,
        so a lifecycle event that beat it is asked to come back — but only for
        as long as the activation could plausibly still be on its way.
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
                if datetime.now(UTC) - event.occurred_at > WEBHOOK_ROW_WAIT_MAX:
                    return WebhookProcessingStatus.ABANDONED, "Subscription not found"
                return WebhookProcessingStatus.DEFERRED, "Subscription not activated yet"


# Single instance
payment_webhook_service = PaymentWebhookService()
