"""Payments: the catalogue, buying Pro from Dodo or Apple, and what the two report back."""

import json
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response

from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.api.v1.middleware.rate_limiter import limiter
from app.constants.log_tags import LogTag
from app.constants.payments import PAYMENT_HISTORY_LIMIT
from app.models.apple_purchase_models import (
    ApplePurchaseResponse,
    AppleWebhookPayload,
    PrepareApplePurchaseRequest,
    PreparedApplePurchase,
    RecordApplePurchaseRequest,
)
from app.models.payment_models import (
    CreateCheckoutSessionRequest,
    CreateSubscriptionRequest,
    CreateSubscriptionResponse,
    CustomerPortalLink,
    DiscountCodesResponse,
    PaymentHistoryEntry,
    PaymentVerificationResponse,
    PlanResponse,
    Seller,
    UserSubscriptionStatus,
    VerifyPaymentRequest,
)
from app.models.webhook_models import (
    DodoWebhookPayload,
    PaymentDeliveryResult,
    PaymentWebhookAckResponse,
    WebhookProcessingStatus,
)
from app.schemas.errors import error_responses
from app.services.analytics_service import capture
from app.services.payments.apple.purchases import (
    prepare_purchase,
    process_notification,
    record_purchase,
)
from app.services.payments.apple.signed_data import (
    ApplePayloadUnreadable,
    AppleSignatureError,
    AppleVerificationUnavailable,
)
from app.services.payments.charges import capture_checkout_started
from app.services.payments.discount_codes import get_discount_codes
from app.services.payments.payment_service import payment_service
from app.services.payments.payment_webhook_service import payment_webhook_service
from app.services.payments.webhook_metrics import PaymentWebhookRejection, observe_payment_webhook
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import (
    SubscriptionCancellationRequested,
)
from shared.py.wide_events import log

router = APIRouter()


@router.get("/plans", responses=error_responses({500: "Failed to get plans"}))
@limiter.route("30/minute")
# evlog-map-disable-next-line audit -- read-only plan catalog lookup, no state change to audit
async def get_plans_endpoint(request: Request, active_only: bool = True) -> list[PlanResponse]:  # noqa: ARG001 -- slowapi's limit requires request in the handler signature
    """Get all available subscription plans."""
    log.set(payment={"operation": "get_plans"})
    try:
        return await payment_service.get_plans(active_only=active_only)
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Error getting plans",
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to get plans") from e


@router.get("/discount-codes")
@limiter.route("60/minute")
# evlog-map-disable-next-line audit -- read-only settings lookup, no state change to audit
async def get_discount_codes_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    user_id: Annotated[str, Depends(get_user_id)],
) -> DiscountCodesResponse:
    """Get the discount codes the clients advertise."""
    log.set(user={"id": user_id}, payment={"operation": "get_discount_codes"})
    return get_discount_codes()


@router.post("/subscriptions", responses=error_responses({500: "Failed to create subscription"}))
@limiter.route("5/minute")
async def create_subscription_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    subscription_data: CreateSubscriptionRequest,
    user_id: Annotated[str, Depends(get_user_id)],
) -> CreateSubscriptionResponse:
    """Create a new subscription and return payment link."""
    log.set(
        user={"id": user_id},
        payment={
            "operation": "create_checkout",
            "plan_type": str(subscription_data.product_id)
            if subscription_data.product_id
            else None,
        },
    )
    try:
        result = await payment_service.create_subscription(
            user_id,
            subscription_data.product_id,
            subscription_data.quantity,
            subscription_data.discount_code,
        )
        log.audit(
            "subscription checkout created",
            actor=user_id,
            resource=str(subscription_data.product_id) if subscription_data.product_id else None,
            provider="dodo",
        )
        capture_checkout_started(
            user_id,
            quantity=subscription_data.quantity,
            source=subscription_data.source,
            checkout_flow="redirect",
            plan_id=subscription_data.product_id,
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Error creating subscription",
            user_id=user_id,
            product_id=str(subscription_data.product_id) if subscription_data.product_id else None,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to create subscription") from e


@router.post("/checkout-session")
@limiter.route("5/minute")
async def create_checkout_session_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    payload: CreateCheckoutSessionRequest,
    user_id: Annotated[str, Depends(get_user_id)],
) -> CreateSubscriptionResponse:
    """Mint the Dodo checkout session the embedded overlay opens.

    Authenticated but deliberately not gated behind Pro — a user without a
    subscription calling this is the whole point of the paid-only flow.
    """
    log.set(
        user={"id": user_id},
        payment={
            "operation": "create_checkout_session",
            "billing_cycle": payload.billing_cycle,
            "source": payload.source,
        },
    )
    pro_checkout = await payment_service.create_pro_checkout(
        user_id, payload.billing_cycle, payload.source
    )
    log.set_ns("payment", session_id=pro_checkout.checkout.subscription_id)
    log.audit(
        "overlay checkout session created",
        actor=user_id,
        resource=pro_checkout.plan.dodo_product_id,
        provider="dodo",
    )
    capture_checkout_started(
        user_id,
        billing_cycle=payload.billing_cycle,
        source=payload.source,
        checkout_flow="overlay",
        plan_id=pro_checkout.plan.dodo_product_id,
    )
    return pro_checkout.checkout


@router.post(
    "/subscriptions/cancel", responses=error_responses({500: "Failed to cancel subscription"})
)
@limiter.route("5/minute")
async def cancel_subscription_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    user_id: Annotated[str, Depends(get_user_id)],
) -> UserSubscriptionStatus:
    """Cancel the user's subscription at the end of the current billing period."""
    log.set(
        user={"id": user_id},
        payment={"operation": "cancel_subscription"},
    )
    try:
        result = await payment_service.cancel_subscription(user_id)
        log.set(
            payment={
                "subscription_id": result.subscription.seller_id if result.subscription else None,
                "status": result.subscription.status if result.subscription else None,
            }
        )
        log.audit(
            "subscription cancellation requested",
            actor=user_id,
            provider="dodo",
        )
        capture(UserId(user_id), SubscriptionCancellationRequested())
        return result
    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Error cancelling subscription",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to cancel subscription") from e


@router.post("/verify-payment", responses=error_responses({500: "Failed to verify payment"}))
@limiter.route("20/minute")
async def verify_payment_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    user_id: Annotated[str, Depends(get_user_id)],
    body: VerifyPaymentRequest = VerifyPaymentRequest(),
) -> PaymentVerificationResponse:
    """Verify if user's payment has been completed."""
    log.set(
        user={"id": user_id},
        payment={"operation": "verify_payment"},
    )
    try:
        result = await payment_service.verify_payment_completion(
            user_id, subscription_id=body.subscription_id
        )
        log.audit("payment verification completed", actor=user_id, provider="dodo")
        return result
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Error verifying payment",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to verify payment") from e


@router.get(
    "/subscription-status", responses=error_responses({500: "Failed to get subscription status"})
)
@limiter.route("60/minute")
# evlog-map-disable-next-line audit -- read-only subscription status lookup, no state change to audit
async def get_subscription_status_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    user_id: Annotated[str, Depends(get_user_id)],
) -> UserSubscriptionStatus:
    """Get user's current subscription status."""
    log.set(
        user={"id": user_id},
        payment={"operation": "get_status"},
    )
    try:
        return await payment_service.get_user_subscription_status(user_id)
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Error getting subscription status",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to get subscription status") from e


@router.post("/customer-portal", responses=error_responses({500: "Failed to open billing portal"}))
@limiter.route("10/minute")
async def create_customer_portal_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    user_id: Annotated[str, Depends(get_user_id)],
) -> CustomerPortalLink:
    """Mint a Dodo customer-portal session (invoices, payment method, cancel, reactivation)."""
    log.set(user={"id": user_id}, payment={"operation": "customer_portal"})
    try:
        link = await payment_service.get_customer_portal_url(user_id)
    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Error creating customer portal session",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to open billing portal") from e
    log.audit("billing portal opened", actor=user_id, provider="dodo")
    return link


@router.get("/payment-history", responses=error_responses({500: "Failed to read payment history"}))
@limiter.route("60/minute")
# evlog-map-disable-next-line audit -- read-only charge history lookup, no state change to audit
async def get_payment_history_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    user_id: Annotated[str, Depends(get_user_id)],
    limit: int = PAYMENT_HISTORY_LIMIT,
) -> list[PaymentHistoryEntry]:
    """This user's charges, newest first (Dodo is the ledger)."""
    log.set(user={"id": user_id}, payment={"operation": "payment_history"})
    try:
        return await payment_service.get_payment_history(user_id, limit=limit)
    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Error reading payment history",
            user_id=user_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to read payment history") from e


@router.get(
    "/invoices/{payment_id}",
    response_class=Response,
    responses=error_responses({500: "Failed to download invoice"}),
)
@limiter.route("20/minute")
async def download_invoice_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    payment_id: str,
    user_id: Annotated[str, Depends(get_user_id)],
) -> Response:
    """Download one of this user's invoice PDFs."""
    log.set(
        user={"id": user_id}, payment={"operation": "invoice_download", "payment_id": payment_id}
    )
    try:
        pdf_bytes = await payment_service.get_invoice_pdf_bytes(user_id, payment_id)
    except HTTPException:
        raise
    except Exception as e:
        log.error(
            f"{LogTag.PAYMENT} Error downloading invoice",
            user_id=user_id,
            payment_id=payment_id,
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to download invoice") from e
    log.audit(
        "invoice downloaded",
        actor=user_id,
        resource=payment_id,
        provider="dodo",
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="invoice-{payment_id}.pdf"'},
    )


def _acknowledge(result: PaymentDeliveryResult) -> PaymentWebhookAckResponse:
    """Answer a seller's delivery: 2xx keeps it done, anything else asks for it again."""
    if result.status == WebhookProcessingStatus.FAILED:
        # The state change never landed. Acknowledging would tell the seller the delivery is
        # done and stop retries — for subscription.active, a paid user never activates.
        # Logged at error, not info, or this reads as a success on every dashboard.
        log.error(
            f"{LogTag.PAYMENT} Webhook not acknowledged; asking the seller to redeliver",
            event_type=result.event_type,
            processing_status=result.status,
            failure_reason=result.message,
        )
        raise HTTPException(status_code=503, detail=result.message)

    if result.status == WebhookProcessingStatus.DEFERRED:
        # Any non-2xx makes the seller redeliver; 409, not 5xx: GAIA is healthy, the delivery is early.
        log.warning(
            f"{LogTag.PAYMENT} Webhook deferred; asking the seller to redeliver once the activation lands",
            event_type=result.event_type,
            processing_status=result.status,
            failure_reason=result.message,
        )
        raise HTTPException(status_code=409, detail=result.message)

    if result.status == WebhookProcessingStatus.ABANDONED:
        # Acknowledged, because a retry cannot land it — but at the level
        # that gets it looked at: this is a paid user GAIA could not
        # activate, or a billing change it could not record.
        log.error(
            f"{LogTag.PAYMENT} Webhook abandoned; the delivery cannot be completed by a retry",
            event_type=result.event_type,
            processing_status=result.status,
            failure_reason=result.message,
        )
    else:
        log.info(
            f"{LogTag.PAYMENT} Webhook processed",
            event_type=result.event_type,
            processing_status=result.status,
        )

    return PaymentWebhookAckResponse(
        event_type=result.event_type,
        processing_status=result.status,
        message=result.message,
    )


@router.post(
    "/webhooks/dodo",
    responses=error_responses(
        {
            400: "Invalid JSON payload",
            401: "Invalid webhook signature",
            409: "Conflict",
            500: "Webhook processing failed",
            503: "Service Unavailable",
        }
    ),
)
async def handle_dodo_webhook(
    request: Request,
    webhook_id: Annotated[str, Header(alias="webhook-id")],
    webhook_timestamp: Annotated[str, Header(alias="webhook-timestamp")],
    webhook_signature: Annotated[str, Header(alias="webhook-signature")],
) -> PaymentWebhookAckResponse:
    """Handle incoming webhooks from Dodo Payments with signature verification."""
    # Set before signature verification so a rejected webhook — the event worth
    # seeing — still carries the payment context instead of emitting bare.
    log.set(payment={"operation": "webhook", "webhook_id": webhook_id})

    # Read outside the try: a client hanging up mid-body is answered by the
    # ClientDisconnect handler, not reported as a webhook processing failure.
    body = await request.body()
    try:
        payload = body.decode("utf-8")

        # Prepare headers for verification
        headers = {
            "webhook-id": webhook_id,
            "webhook-timestamp": webhook_timestamp,
            "webhook-signature": webhook_signature,
        }

        # Verify webhook signature using Standard Webhooks library
        if not payment_webhook_service.verify_webhook_signature(payload, headers):
            observe_payment_webhook(Seller.DODO, PaymentWebhookRejection.INVALID_SIGNATURE)
            log.warning(f"{LogTag.PAYMENT} Invalid webhook signature", webhook_id=webhook_id)
            raise HTTPException(status_code=401, detail="Invalid webhook signature")

        # Raw provider payload: process_webhook validates it into DodoWebhookEvent
        # and answers with a processing result rather than raising, so the reply
        # below is driven by what GAIA managed to do with the event.
        webhook_data = cast("DodoWebhookPayload", json.loads(payload))

        # Process the webhook with idempotency check using webhook_id
        result = await payment_webhook_service.process_webhook(webhook_data, webhook_id)
        observe_payment_webhook(Seller.DODO, result.status)
        log.set_ns("payment", event_type=result.event_type)

        log.audit(
            "payment webhook processed",
            actor="dodo-webhook",
            event_type=result.event_type,
            processing_status=result.status,
        )
        return _acknowledge(result)

    except HTTPException:
        raise
    except json.JSONDecodeError as exc:
        observe_payment_webhook(Seller.DODO, PaymentWebhookRejection.ERROR)
        log.error(
            f"{LogTag.PAYMENT} Invalid JSON in webhook payload", error_type=type(exc).__name__
        )
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
    except Exception as e:
        observe_payment_webhook(Seller.DODO, PaymentWebhookRejection.ERROR)
        log.error(
            f"{LogTag.PAYMENT} Error processing webhook",
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Webhook processing failed") from e


@router.post(
    "/apple/prepare",
    responses=error_responses(
        {
            404: "Pro is not sold in the app here",
            409: "Active subscription exists",
        }
    ),
)
@limiter.route("10/minute")
async def prepare_apple_purchase_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    payload: PrepareApplePurchaseRequest,
    user_id: Annotated[str, Depends(get_user_id)],
) -> PreparedApplePurchase:
    """Return what the phone needs to open Apple's sheet; 409 when the user already pays."""
    log.set(
        user={"id": user_id},
        payment={
            "operation": "prepare_apple_purchase",
            "billing_cycle": payload.billing_cycle,
            "source": payload.source,
        },
    )
    prepared = await prepare_purchase(user_id, payload.billing_cycle)
    log.audit(
        "app store purchase started", actor=user_id, resource=prepared.product_id, provider="apple"
    )
    capture_checkout_started(
        user_id,
        billing_cycle=payload.billing_cycle,
        source=payload.source,
        checkout_flow="app_store",
        plan_id=prepared.product_id,
    )
    return prepared


@router.post(
    "/apple/transactions",
    responses=error_responses(
        {
            400: "Apple did not sign this purchase, or it lacks something GAIA needs",
            404: "Pro is not sold in the app here",
            503: "Apple could not be reached",
        }
    ),
)
@limiter.route("20/minute")
async def record_apple_purchase_endpoint(
    request: Request,  # noqa: ARG001 -- framework contract
    payload: RecordApplePurchaseRequest,
    user_id: Annotated[str, Depends(get_user_id)],
) -> ApplePurchaseResponse:
    """Take a purchase from the phone that made or restored it."""
    log.set(user={"id": user_id}, payment={"operation": "record_apple_purchase"})
    try:
        recorded = await record_purchase(user_id, payload.signed_transaction)
    except AppleSignatureError as error:
        log.audit("app store purchase refused", actor=user_id, provider="apple", reason=str(error))
        raise HTTPException(status_code=400, detail="Apple did not sign this purchase") from error
    except AppleVerificationUnavailable as error:
        log.warning(f"{LogTag.PAYMENT} Apple purchase not verified yet", error=str(error))
        raise HTTPException(status_code=503, detail="Apple could not be reached") from error
    except ApplePayloadUnreadable as error:
        log.error(f"{LogTag.PAYMENT} Apple purchase is missing a field", error=str(error))
        raise HTTPException(status_code=400, detail="This purchase could not be read") from error
    log.audit(
        "app store purchase recorded",
        actor=user_id,
        provider="apple",
        outcome=recorded.outcome.value,
    )
    return recorded


@router.post(
    "/webhooks/apple",
    responses=error_responses(
        {
            400: "Apple sent a notification without something GAIA needs",
            401: "Invalid webhook signature",
            404: "Pro is not sold in the app here",
            409: "Conflict",
            503: "Could not verify the signature",
        }
    ),
)
async def handle_apple_webhook(payload: AppleWebhookPayload) -> PaymentWebhookAckResponse:
    """Handle an App Store server notification; Apple's signature is what authenticates it."""
    log.set(payment={"operation": "webhook"})
    try:
        result = await process_notification(payload.signedPayload)
    except AppleSignatureError as error:
        observe_payment_webhook(Seller.APPLE, PaymentWebhookRejection.INVALID_SIGNATURE)
        log.warning(f"{LogTag.PAYMENT} Invalid webhook signature", error=str(error))
        raise HTTPException(status_code=401, detail="Invalid webhook signature") from error
    except AppleVerificationUnavailable as error:
        log.warning(f"{LogTag.PAYMENT} Webhook not verified; asking for it again", error=str(error))
        raise HTTPException(status_code=503, detail="Could not verify the signature") from error
    except ApplePayloadUnreadable as error:
        observe_payment_webhook(Seller.APPLE, PaymentWebhookRejection.ERROR)
        log.error(f"{LogTag.PAYMENT} Apple notification is missing a field", error=str(error))
        raise HTTPException(status_code=400, detail="Unreadable notification") from error
    observe_payment_webhook(Seller.APPLE, result.status)
    log.set_ns("payment", event_type=result.event_type)
    log.audit(
        "payment webhook processed",
        actor="apple-webhook",
        event_type=result.event_type,
        processing_status=result.status,
    )
    return _acknowledge(result)
