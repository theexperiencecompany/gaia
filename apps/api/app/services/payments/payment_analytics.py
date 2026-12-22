"""The one place a Dodo payment becomes a product analytics event."""

from app.constants.log_tags import LogTag
from app.models.webhook_models import DodoPaymentData
from app.services.analytics_service import capture
from app.services.payments.revenue_properties import payment_revenue_properties
from app.services.payments.subscription_events import is_unclaimed_guest
from app.utils.money import to_major_units
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import PaymentFailed, PaymentSucceeded
from shared.py.wide_events import log


async def capture_payment(
    event_type: type[PaymentSucceeded | PaymentFailed], payment_data: DodoPaymentData
) -> None:
    """Capture a payment against the GAIA user who made it.

    The id comes off the payment's own metadata. Without a valid one the event is not
    sent (an anonymous payment would split the person's funnel) and the gap is logged,
    except for a guest checkout, whose claim captures it once the payer has an account.
    """
    if is_unclaimed_guest(payment_data.metadata):
        return
    try:
        user_id = UserId(str(payment_data.metadata.user_id))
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


async def capture_payment_succeeded(payment_data: DodoPaymentData) -> None:
    """Count one charge: from the webhook, or from the claim when a guest paid it."""
    await capture_payment(PaymentSucceeded, payment_data)
