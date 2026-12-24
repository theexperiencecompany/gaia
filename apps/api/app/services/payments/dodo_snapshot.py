"""Dodo's reading of a subscription, turned into the snapshot GAIA's billing writer takes."""

from app.models.payment_models import Seller
from app.models.subscription_snapshot import SubscriptionSnapshot
from app.models.webhook_models import DodoSubscriptionData


def dodo_snapshot(data: DodoSubscriptionData) -> SubscriptionSnapshot:
    """Translate Dodo's payload; an owner it does not name is looked up by the payer's email."""
    reports_cancel = "cancel_at_next_billing_date" in data.model_fields_set
    return SubscriptionSnapshot(
        seller=Seller.DODO,
        subscription_id=data.subscription_id,
        product_id=data.product_id,
        # "" is a metadata field Dodo kept blank, not a user.
        user_id=data.metadata.user_id or None,
        payer_email=data.customer.email,
        customer_id=data.customer.customer_id,
        quantity=data.quantity,
        currency=data.currency,
        recurring_pre_tax_amount=data.recurring_pre_tax_amount,
        payment_frequency_count=data.payment_frequency_count,
        payment_frequency_interval=data.payment_frequency_interval,
        subscription_period_count=data.subscription_period_count,
        subscription_period_interval=data.subscription_period_interval,
        next_billing_date=data.next_billing_date,
        previous_billing_date=data.previous_billing_date,
        cancel_at_next_billing_date=data.cancel_at_next_billing_date if reports_cancel else None,
        cancelled_at=data.cancelled_at,
        discount_id=data.discount_id,
    )
