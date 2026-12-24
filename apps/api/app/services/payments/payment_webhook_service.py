"""What GAIA does with each Dodo webhook; webhook_delivery.py keeps it to once."""

from collections.abc import Awaitable, Callable
from functools import partial

from standardwebhooks.webhooks import Webhook

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.payment_models import ProcessedWebhookUpdate, Seller
from app.models.webhook_models import (
    PAYMENT_EVENT_PREFIX,
    DodoPaymentData,
    DodoWebhookEvent,
    DodoWebhookEventType,
    DodoWebhookLogFields,
    DodoWebhookPayload,
    PaymentDeliveryResult,
    WebhookProcessingStatus,
)
from app.services.payments.charges import (
    Charge,
    capture_payment_failed,
    capture_payment_succeeded,
)
from app.services.payments.dodo_snapshot import dodo_snapshot
from app.services.payments.revenue_properties import payment_revenue_properties
from app.services.payments.subscription_events import (
    SubscriptionEvent,
    SubscriptionEventKind,
    apply_subscription_event,
)
from app.services.payments.webhook_delivery import HandledDelivery, process_delivery, reply_for
from shared.py.wide_events import log

INVALID_PAYMENT_DATA = "Invalid payment data"


WebhookHandler = Callable[[DodoWebhookEvent], Awaitable[PaymentDeliveryResult]]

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


def _outcome_of(result: PaymentDeliveryResult, event: DodoWebhookEvent) -> ProcessedWebhookUpdate:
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


def _charge(payment: DodoPaymentData) -> Charge:
    """Restate Dodo's payment as the charge every seller's is counted as."""
    return Charge(
        seller=Seller.DODO,
        user_id=payment.metadata.user_id,
        payment_id=payment.payment_id,
        amount_minor=payment.total_amount,
        currency=payment.currency,
        revenue=payment_revenue_properties(payment),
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
    ) -> PaymentDeliveryResult:
        """Process a Dodo payment webhook exactly once."""
        event_type = str(webhook_data.get("type", "unknown"))

        async def handle() -> HandledDelivery:
            result, event = await self._handle_claimed(webhook_data, webhook_id, event_type)
            outcome = _outcome_of(result, event)
            return HandledDelivery(result=result, outcome=outcome, user_id=outcome.user_id)

        return await process_delivery(webhook_id, event_type, handle)

    async def _handle_claimed(
        self, webhook_data: DodoWebhookPayload, webhook_id: str, event_type_raw: str
    ) -> tuple[PaymentDeliveryResult, DodoWebhookEvent]:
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
                PaymentDeliveryResult(
                    event_type=event.type,
                    status=WebhookProcessingStatus.IGNORED,
                    message=f"No handler for {event.type}",
                ),
                event,
            )

        result = await handler(event)
        log.info(f"{LogTag.PAYMENT} Webhook processed", type=event.type, status=result.status)
        return result, event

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

    # Payment event handlers
    @unit_of_work
    async def _handle_payment_succeeded(self, event: DodoWebhookEvent) -> PaymentDeliveryResult:
        """Handle successful payment - just log, subscription activation handles the rest."""
        payment_data = event.get_payment_data()
        if not payment_data:
            raise ValueError(INVALID_PAYMENT_DATA)

        log.info(f"{LogTag.PAYMENT} Payment succeeded", payment_id=payment_data.payment_id)

        current_unit().after_commit(partial(capture_payment_succeeded, _charge(payment_data)))

        return PaymentDeliveryResult(
            event_type=event.type,
            status=WebhookProcessingStatus.PROCESSED,
            message="Payment success logged",
            payment_id=payment_data.payment_id,
            subscription_id=payment_data.subscription_id,
        )

    @unit_of_work
    async def _handle_payment_failed(self, event: DodoWebhookEvent) -> PaymentDeliveryResult:
        payment_data = event.get_payment_data()
        if not payment_data:
            raise ValueError(INVALID_PAYMENT_DATA)

        log.warning(f"{LogTag.PAYMENT} Payment failed", payment_id=payment_data.payment_id)

        current_unit().after_commit(partial(capture_payment_failed, _charge(payment_data)))

        return PaymentDeliveryResult(
            event_type=event.type,
            status=WebhookProcessingStatus.PROCESSED,
            message="Payment failure logged",
            payment_id=payment_data.payment_id,
            subscription_id=payment_data.subscription_id,
        )

    async def _handle_payment_processing(self, event: DodoWebhookEvent) -> PaymentDeliveryResult:
        """Handle payment processing status."""
        payment_data = event.get_payment_data()
        if not payment_data:
            raise ValueError(INVALID_PAYMENT_DATA)

        return PaymentDeliveryResult(
            event_type=event.type,
            status=WebhookProcessingStatus.PROCESSED,
            message="Payment processing noted",
            payment_id=payment_data.payment_id,
            subscription_id=payment_data.subscription_id,
        )

    async def _handle_payment_cancelled(self, event: DodoWebhookEvent) -> PaymentDeliveryResult:
        payment_data = event.get_payment_data()
        if not payment_data:
            raise ValueError(INVALID_PAYMENT_DATA)

        return PaymentDeliveryResult(
            event_type=event.type,
            status=WebhookProcessingStatus.PROCESSED,
            message="Payment cancellation noted",
            payment_id=payment_data.payment_id,
            subscription_id=payment_data.subscription_id,
        )

    # Subscription event handlers
    async def _handle_subscription_event(self, event: DodoWebhookEvent) -> PaymentDeliveryResult:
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
        status, message = reply_for(applied.outcome, kind, event.occurred_at)
        return PaymentDeliveryResult(
            event_type=event.type,
            status=status,
            message=message,
            subscription_id=sub_data.subscription_id,
        )


# Single instance
payment_webhook_service = PaymentWebhookService()
