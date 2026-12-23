"""Revenue properties on payment and subscription analytics events.

One tax rule, named in every property: amounts are pre-tax. A charge carries
what the customer paid in their own currency and, when Dodo settles in USD,
the USD that reached GAIA. A subscription event has no settlement, so it
carries only the local recurring price. A zero amount is a real
discount-code charge and is reported as 0, never dropped. A null tax is
Dodo collecting none, so the whole amount is pre-tax.
"""

from dataclasses import dataclass

from app.constants.log_tags import LogTag
from app.models.subscription_snapshot import SubscriptionSnapshot
from app.models.webhook_models import DodoPaymentData
from app.utils.money import to_major_units
from shared.py.wide_events import log

USD = "USD"


@dataclass(frozen=True)
class PaymentRevenue:
    """A charge's pre-tax amount in its own currency, and the pre-tax USD when Dodo settled in USD."""

    amount_charged_pre_tax: float
    currency_charged: str
    amount_usd_pre_tax: float | None


@dataclass(frozen=True)
class SubscriptionRevenue:
    """A subscription's recurring price in its own currency."""

    #: The price as the seller states it: before tax for Dodo, what the buyer pays for Apple.
    amount: float | None
    #: None where the seller does not say how much of the price is tax.
    amount_charged_pre_tax: float | None
    currency_charged: str


def _major(amount_minor: int | None, currency: str) -> float | None:
    return None if amount_minor is None else float(to_major_units(amount_minor, currency))


def payment_revenue_properties(payment: DodoPaymentData) -> PaymentRevenue:
    """Pre-tax charged amount and currency, plus the pre-tax USD settlement."""
    amount_usd_pre_tax: float | None = None
    if payment.settlement_currency.upper() == USD:
        amount_usd_pre_tax = float(
            to_major_units(payment.settlement_amount - (payment.settlement_tax or 0), USD)
        )
    else:
        log.error(
            f"{LogTag.PAYMENT} Payment settled in a currency other than USD; amount_usd_pre_tax not sent",
            payment_id=payment.payment_id,
            settlement_currency=payment.settlement_currency,
        )
    return PaymentRevenue(
        amount_charged_pre_tax=float(
            to_major_units(payment.total_amount - (payment.tax or 0), payment.currency)
        ),
        currency_charged=payment.currency,
        amount_usd_pre_tax=amount_usd_pre_tax,
    )


def subscription_revenue_properties(data: SubscriptionSnapshot) -> SubscriptionRevenue:
    """Read a subscription's recurring price, before tax only where the seller says so."""
    pre_tax = _major(data.recurring_pre_tax_amount, data.currency)
    return SubscriptionRevenue(
        amount=pre_tax if pre_tax is not None else _major(data.price_amount, data.currency),
        amount_charged_pre_tax=pre_tax,
        currency_charged=data.currency,
    )
