"""Count each checkout and charge once, whichever seller it is with."""

from dataclasses import dataclass
from typing import Literal

from app.constants.log_tags import LogTag
from app.models.payment_models import CheckoutSource, PlanDuration, Seller
from app.services.analytics_service import capture
from app.services.payments.revenue_properties import PaymentRevenue
from app.utils.money import to_major_units
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import (
    PaymentCheckoutStarted,
    PaymentFailed,
    PaymentSucceeded,
)
from shared.py.wide_events import log


def capture_checkout_started(
    user_id: str,
    *,
    checkout_flow: Literal["redirect", "overlay", "app_store"],
    plan_id: str,
    source: CheckoutSource | None,
    billing_cycle: PlanDuration | None = None,
    quantity: int | None = None,
) -> None:
    """Count someone starting to buy Pro."""
    capture(
        UserId(user_id),
        PaymentCheckoutStarted(
            checkout_flow=checkout_flow,
            plan_id=plan_id,
            source=source,
            billing_cycle=billing_cycle,
            quantity=quantity,
        ),
    )


@dataclass(frozen=True)
class Charge:
    """One attempt to take money, in the terms every seller can state."""

    seller: Seller
    #: The user the charge names; None or malformed when it names nobody GAIA knows.
    user_id: str | None
    payment_id: str
    amount_minor: int
    currency: str
    #: What it was before tax; None when the seller does not say.
    revenue: PaymentRevenue | None = None


async def capture_payment_succeeded(charge: Charge) -> None:
    """Count a payment that went through."""
    _capture(PaymentSucceeded, charge)


async def capture_payment_failed(charge: Charge) -> None:
    """Count a payment that was refused."""
    _capture(PaymentFailed, charge)


def _capture(event_type: type[PaymentSucceeded | PaymentFailed], charge: Charge) -> None:
    """Capture a charge against the GAIA user who made it.

    A webhook has no authenticated request, so the id comes off the charge itself. Without a
    valid one the event is not sent (an anonymous payment would split the person's funnel) and
    the gap is logged.
    """
    try:
        user_id = UserId(str(charge.user_id))
    except ValueError:
        log.warning(
            f"{LogTag.PAYMENT} Payment carries no valid GAIA user id; analytics not captured",
            failure_reason="unattributable_payment",
            analytics_event=event_type.event,
            payment_id=charge.payment_id,
        )
        return

    revenue = charge.revenue
    capture(
        user_id,
        event_type(
            seller=charge.seller.value,
            payment_id=charge.payment_id,
            amount=float(to_major_units(charge.amount_minor, charge.currency)),
            currency=charge.currency,
            amount_charged_pre_tax=revenue.amount_charged_pre_tax if revenue else None,
            currency_charged=revenue.currency_charged if revenue else None,
            amount_usd_pre_tax=revenue.amount_usd_pre_tax if revenue else None,
        ),
    )
