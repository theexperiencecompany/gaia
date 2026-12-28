"""Dodo's payment webhooks for one Pro purchase, signed the way the API verifies them.

Imports no settings, so a harness outside a configured worktree can use it too.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from standardwebhooks.webhooks import Webhook

from app.models.webhook_models import (
    DodoBillingData,
    DodoCustomerData,
    DodoPaymentData,
    DodoSubscriptionData,
    DodoSubscriptionMetadata,
    DodoWebhookEvent,
    DodoWebhookEventType,
)

DODO_WEBHOOK_PATH = "/payments/webhooks/dodo"
# A Pro price in cents; the webhook reports it, nothing is charged.
PRO_PRICE_CENTS = 2000
CURRENCY = "USD"
BILLING_COUNTRY = "US"

DodoEventData = DodoSubscriptionData | DodoPaymentData


def signed_dodo_webhook(
    signer: Webhook, kind: DodoWebhookEventType, data: DodoEventData
) -> tuple[str, dict[str, str]]:
    """Return the body and headers Dodo sends for one event, signed as the API verifies them."""
    now = datetime.now(UTC)
    payload = DodoWebhookEvent(
        business_id="analytics-e2e",
        type=kind.value,
        timestamp=now.isoformat(),
        data=data.model_dump(mode="json"),
    ).model_dump_json()
    webhook_id = f"analytics-e2e-{uuid4()}"
    headers = {
        "webhook-id": webhook_id,
        "webhook-timestamp": str(int(now.timestamp())),
        "webhook-signature": signer.sign(webhook_id, now, payload),
        "content-type": "application/json",
    }
    return payload, headers


def dodo_payment_events(
    user_id: str, email: str, product_id: str
) -> list[tuple[DodoWebhookEventType, DodoEventData]]:
    """Return the subscription.active, then payment.succeeded, Dodo sends when this user buys Pro."""
    now = datetime.now(UTC)
    customer = DodoCustomerData(customer_id=f"cus_{user_id}", email=email, name="E2E")
    billing = DodoBillingData(country=BILLING_COUNTRY)
    metadata = DodoSubscriptionMetadata(user_id=user_id)
    subscription_id = f"sub_e2e_{uuid4().hex}"
    subscription = DodoSubscriptionData(
        subscription_id=subscription_id,
        product_id=product_id,
        customer=customer,
        billing=billing,
        status="active",
        currency=CURRENCY,
        quantity=1,
        recurring_pre_tax_amount=PRO_PRICE_CENTS,
        payment_frequency_count=1,
        payment_frequency_interval="Month",
        subscription_period_count=1,
        subscription_period_interval="Year",
        created_at=now,
        metadata=metadata,
    )
    paid = DodoPaymentData(
        payment_id=f"pay_e2e_{uuid4().hex}",
        subscription_id=subscription_id,
        business_id="analytics-e2e",
        brand_id="analytics-e2e",
        customer=customer,
        billing=billing,
        currency=CURRENCY,
        total_amount=PRO_PRICE_CENTS,
        settlement_amount=PRO_PRICE_CENTS,
        settlement_currency=CURRENCY,
        tax=0,
        settlement_tax=0,
        status="succeeded",
        payment_method="card",
        created_at=now.isoformat(),
        metadata=metadata,
    )
    return [
        (DodoWebhookEventType.SUBSCRIPTION_ACTIVE, subscription),
        (DodoWebhookEventType.PAYMENT_SUCCEEDED, paid),
    ]
