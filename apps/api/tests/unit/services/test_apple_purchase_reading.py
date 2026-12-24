"""How an Apple purchase becomes the billing writer's own terms."""

from datetime import UTC, datetime

import pytest

from app.models.apple_purchase_models import (
    AppleNoticeKind,
    AppleNotification,
    ApplePurchase,
    AppleRenewal,
)
from app.models.payment_models import Seller, SubscriptionStatus
from app.services.payments.apple.purchases import _kind_of, apple_snapshot
from app.services.payments.subscription_events import SubscriptionEventKind

MONTHLY = "io.heygaia.gaiamobile.pro.monthly"
YEARLY = "io.heygaia.gaiamobile.pro.yearly"
START = datetime(2026, 12, 5, tzinfo=UTC)
END = datetime(2027, 1, 5, tzinfo=UTC)
GRACE = datetime(2027, 1, 8, tzinfo=UTC)
USER = "6812f0b3c9a14e2b7d5a91cc"


def _purchase(**overrides: object) -> ApplePurchase:
    return ApplePurchase.model_validate(
        {
            "original_transaction_id": "2000000001",
            "transaction_id": "2000000009",
            "product_id": MONTHLY,
            "status": SubscriptionStatus.ACTIVE,
            "account_token": None,
            "price_amount": 3399,
            "currency": "USD",
            "quantity": 1,
            "period_start": START,
            "period_end": END,
            "is_family_shared": False,
            "is_test": False,
            "signed_at": START,
            **overrides,
        }
    )


def _renewal(**overrides: object) -> AppleRenewal:
    return AppleRenewal.model_validate(
        {"will_renew": True, "next_product_id": MONTHLY, "grace_until": None, **overrides}
    )


def test_a_purchase_is_one_subscription_priced_as_the_buyer_pays_it() -> None:
    snapshot = apple_snapshot(_purchase(product_id=YEARLY), _renewal(next_product_id=YEARLY), USER)

    assert snapshot.model_dump() == {
        "seller": Seller.APPLE,
        "subscription_id": "2000000001",
        "product_id": YEARLY,
        "user_id": USER,
        "payer_email": None,
        "customer_id": None,
        "quantity": 1,
        "currency": "USD",
        "recurring_pre_tax_amount": None,
        "price_amount": 3399,
        "payment_frequency_count": 1,
        "payment_frequency_interval": "Year",
        "subscription_period_count": 1,
        "subscription_period_interval": "Year",
        "next_billing_date": END,
        "previous_billing_date": START,
        "cancel_at_next_billing_date": False,
        "cancelled_at": None,
        "discount_id": None,
        "next_product_id": None,
        "grace_until": None,
        "is_test": False,
    }


def test_what_a_phone_cannot_see_is_left_unsaid() -> None:
    snapshot = apple_snapshot(_purchase(is_test=True), None, USER)

    assert snapshot.cancel_at_next_billing_date is None
    assert (snapshot.next_product_id, snapshot.grace_until) == (None, None)
    assert snapshot.is_test


def test_the_renewal_says_what_comes_next() -> None:
    renewal = _renewal(will_renew=False, next_product_id=YEARLY, grace_until=GRACE)

    snapshot = apple_snapshot(_purchase(), renewal, USER)

    assert snapshot.cancel_at_next_billing_date is True
    assert (snapshot.next_product_id, snapshot.grace_until) == (YEARLY, GRACE)


def test_a_purchase_taken_back_ends_now_not_at_its_periods_end() -> None:
    refunded = _purchase(status=SubscriptionStatus.CANCELLED)
    assert (
        apple_snapshot(refunded, _renewal(will_renew=False), USER).cancel_at_next_billing_date
        is False
    )


def test_a_product_gaia_does_not_sell_is_refused_by_name() -> None:
    with pytest.raises(ValueError, match="^Apple sold a product GAIA does not know: com.other$"):
        apple_snapshot(_purchase(product_id="com.other"), None, USER)


@pytest.mark.parametrize(
    ("notice", "status", "renewal", "kind"),
    [
        (AppleNoticeKind.SUBSCRIBED, "active", _renewal(), SubscriptionEventKind.ACTIVATED),
        (AppleNoticeKind.RENEWED, "active", _renewal(), SubscriptionEventKind.RENEWED),
        # Renewing with renewal already turned off again is still a renewal.
        (
            AppleNoticeKind.RENEWED,
            "active",
            _renewal(will_renew=False),
            SubscriptionEventKind.RENEWED,
        ),
        (
            AppleNoticeKind.OTHER,
            "active",
            _renewal(will_renew=False),
            SubscriptionEventKind.CANCELLED,
        ),
        (AppleNoticeKind.OTHER, "active", _renewal(), SubscriptionEventKind.ACTIVATED),
        (AppleNoticeKind.OTHER, "active", None, SubscriptionEventKind.ACTIVATED),
        # What Apple says the status is outranks what the notification is called.
        (AppleNoticeKind.RENEWED, "expired", _renewal(), SubscriptionEventKind.EXPIRED),
        (AppleNoticeKind.OTHER, "on_hold", _renewal(), SubscriptionEventKind.ON_HOLD),
        (AppleNoticeKind.OTHER, "cancelled", _renewal(), SubscriptionEventKind.CANCELLED),
    ],
)
def test_a_notification_is_the_change_it_reports(
    notice: AppleNoticeKind, status: str, renewal: AppleRenewal | None, kind: SubscriptionEventKind
) -> None:
    purchase = _purchase(status=SubscriptionStatus(status))
    notification = AppleNotification(
        notification_id="n1",
        event_type=notice.value,
        kind=notice,
        purchase=purchase,
        renewal=renewal,
    )
    assert _kind_of(notification, purchase) is kind
