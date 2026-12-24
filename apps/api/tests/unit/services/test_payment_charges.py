"""One charge is counted once on the user who made it, in the words its seller could give."""

from collections.abc import Awaitable, Callable
from unittest.mock import patch

import pytest

from app.models.payment_models import Seller
from app.models.subscription_snapshot import SubscriptionSnapshot
from app.services.payments.charges import (
    Charge,
    capture_payment_failed,
    capture_payment_succeeded,
)
from app.services.payments.revenue_properties import (
    PaymentRevenue,
    SubscriptionRevenue,
    subscription_revenue_properties,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import PaymentFailed, PaymentSucceeded

USER = "6812f0b3c9a14e2b7d5a91cc"


@pytest.mark.parametrize(
    ("count", "event"),
    [(capture_payment_succeeded, PaymentSucceeded), (capture_payment_failed, PaymentFailed)],
)
async def test_what_dodo_says_before_tax_is_counted_with_the_charge(
    count: Callable[[Charge], Awaitable[None]], event: type[PaymentSucceeded | PaymentFailed]
) -> None:
    charge = Charge(
        seller=Seller.DODO,
        user_id=USER,
        payment_id="pay_1",
        amount_minor=3540,
        currency="EUR",
        revenue=PaymentRevenue(
            amount_charged_pre_tax=30.0, currency_charged="EUR", amount_usd_pre_tax=32.5
        ),
    )
    with patch("app.services.payments.charges.capture") as capture:
        await count(charge)

    capture.assert_called_once_with(
        UserId(USER),
        event(
            seller="dodo",
            payment_id="pay_1",
            amount=35.4,
            currency="EUR",
            amount_charged_pre_tax=30.0,
            currency_charged="EUR",
            amount_usd_pre_tax=32.5,
        ),
    )


@pytest.mark.parametrize("user_id", [None, "someone@example.com"])
async def test_a_charge_naming_no_gaia_user_is_not_counted(user_id: str | None) -> None:
    charge = Charge(Seller.DODO, user_id, "pay_1", 3000, "USD")
    with patch("app.services.payments.charges.capture") as capture:
        await capture_payment_succeeded(charge)
    capture.assert_not_called()


@pytest.mark.parametrize(
    ("before_tax", "paid", "amount"), [(3000, None, 30.0), (None, 3399, 33.99), (0, 3399, 0.0)]
)
def test_a_subscriptions_price_is_before_tax_only_where_the_seller_says_so(
    before_tax: int | None, paid: int | None, amount: float
) -> None:
    snapshot = SubscriptionSnapshot(
        seller=Seller.APPLE if before_tax is None else Seller.DODO,
        subscription_id="1",
        product_id="p",
        user_id=USER,
        payer_email=None,
        customer_id=None,
        quantity=1,
        currency="USD",
        recurring_pre_tax_amount=before_tax,
        price_amount=paid,
        payment_frequency_count=1,
        payment_frequency_interval="Month",
        subscription_period_count=1,
        subscription_period_interval="Month",
        next_billing_date=None,
        previous_billing_date=None,
        cancel_at_next_billing_date=None,
        cancelled_at=None,
        discount_id=None,
    )
    assert subscription_revenue_properties(snapshot) == SubscriptionRevenue(
        amount=amount,
        amount_charged_pre_tax=None if before_tax is None else amount,
        currency_charged="USD",
    )
