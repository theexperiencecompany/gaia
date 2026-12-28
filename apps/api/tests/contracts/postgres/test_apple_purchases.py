"""Pro bought through Apple, from Apple's signed words to what the account has.

Real: the signature check, the claim, the billing writer and Postgres. Apple is a stand-in with
its own certificate chain (tests/apple_signing.py); the after-commit effects are recorded.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, call, patch

from fastapi import HTTPException
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests._harness.waits import until
from tests.apple_signing import FakeApple, ms, notice, renewal_info, transaction, trusted_apple
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.test_payment_webhook_claim import _delivery, _rows
from tests.helpers import present

from app.config.deployment import DeploymentKind, baseline_profile
from app.db.repositories.users import user_repository
from app.models.apple_purchase_models import ApplePurchase, ApplePurchaseOutcome
from app.models.payment_models import (
    PlanDuration,
    PlanResponse,
    PlanTier,
    PlanType,
    Seller,
    SubscriptionPrice,
)
from app.models.webhook_models import WebhookProcessingStatus
from app.services.account_deletion import erase
from app.services.payments.apple import products, purchases
from app.services.payments.apple.account_token import account_token
from app.services.payments.payment_service import DodoPaymentService, payment_service
from app.services.payments.payment_webhook_service import payment_webhook_service
from shared.py.analytics.catalog.billing import PaymentSucceeded
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pro_plan")

NOW = datetime.now(UTC).replace(microsecond=0)
ENDS = NOW + timedelta(days=30)
YEARLY = "io.heygaia.gaiamobile.pro.yearly"
STATE = (
    "SELECT status, cancel_at_next_billing_date, grace_until IS NOT NULL, next_product_id"
    " FROM subscriptions"
)


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with (
        patch("app.services.payments.charges.capture") as capture,
        patch("app.services.payments.webhook_delivery.schedule_account_sync", MagicMock()),
        patch("app.services.payments.subscription_events.track_subscription_event") as track,
        patch("app.services.payments.subscription_events.identify_user"),
        patch(
            "app.services.payments.subscription_events.invalidate_plan_cache", AsyncMock()
        ) as written,
        patch.object(purchases, "invalidate_plan_cache", AsyncMock()) as dropped,
    ):
        capture.tracked, capture.written, capture.dropped = track, written, dropped
        yield capture


@pytest.fixture
def apple(captured: MagicMock) -> Iterator[FakeApple]:
    """Make this the Apple a production deployment trusts."""
    profile = baseline_profile(DeploymentKind.PRODUCTION)
    with trusted_apple() as trusted, patch.object(type(products.settings), "deployment", profile):
        yield trusted


def _bought(user_id: str, minute: int = 0, **overrides: object) -> dict[str, object]:
    return transaction(
        **{
            "appAccountToken": str(account_token(user_id)),
            "purchaseDate": ms(NOW),
            "expiresDate": ms(ENDS),
            "signedDate": ms(NOW + timedelta(minutes=minute)),
            **overrides,
        }
    )


async def _notify(
    apple: FakeApple,
    user_id: str,
    kind: str,
    minute: int,
    status: int = 1,
    *,
    renewal: dict[str, object] | None = None,
    **bought: object,
) -> WebhookProcessingStatus:
    environment = str(bought.get("environment", "Production"))
    signed = notice(
        apple,
        kind,
        status,
        renewal={**(renewal or renewal_info()), "environment": environment},
        uuid=f"notice-{kind}-{minute}",
        environment=environment,
        signedTransactionInfo=apple.sign(_bought(user_id, minute, **bought)),
    )
    return (await purchases.process_notification(signed)).status


async def test_the_phone_and_apple_reporting_one_purchase_together_leave_one_active_row(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple, captured: MagicMock
) -> None:
    user_id = await make_user(new_object_id())

    recorded, notified = await asyncio.gather(
        purchases.record_purchase(user_id, apple.sign(_bought(user_id))),
        _notify(apple, user_id, "SUBSCRIBED", 1),
    )

    assert recorded.outcome is ApplePurchaseOutcome.ACTIVE
    assert notified is WebhookProcessingStatus.PROCESSED
    assert await _rows(
        pg_engine,
        "SELECT user_id, apple_original_transaction_id, status, price_amount FROM subscriptions",
    ) == [(user_id, "2000000001", "active", 3399)]
    [paid] = captured.call_args_list
    assert paid.args[1] == PaymentSucceeded(
        seller="apple", payment_id="2000000009", amount=33.99, currency="USD"
    )
    captured.tracked.assert_called_once()


async def test_a_notification_is_acted_on_once(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple, captured: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)

    again = await _notify(apple, user_id, "SUBSCRIBED", 1)

    assert again is WebhookProcessingStatus.IGNORED
    captured.assert_called_once()


@pytest.mark.parametrize(
    ("report", "state"),
    [
        (
            ("DID_CHANGE_RENEWAL_STATUS", 1, {"autoRenewStatus": 0}),
            ("active", True, False, None),
        ),
        (
            ("DID_CHANGE_RENEWAL_PREF", 1, {"autoRenewProductId": YEARLY}),
            ("active", False, False, YEARLY),
        ),
        (
            ("DID_FAIL_TO_RENEW", 4, {"gracePeriodExpiresDate": ms(ENDS)}),
            ("active", False, True, None),
        ),
        (("DID_FAIL_TO_RENEW", 3, {}), ("on_hold", False, False, None)),
        (("EXPIRED", 2, {"autoRenewStatus": 0}), ("expired", False, False, None)),
        (("REFUND", 5, {}), ("cancelled", False, False, None)),
    ],
)
async def test_each_moment_leaves_the_row_as_apple_describes_it(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    apple: FakeApple,
    report: tuple[str, int, dict[str, object]],
    state: tuple[object, ...],
) -> None:
    kind, status, renewal = report
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)

    await _notify(apple, user_id, kind, 2, status, renewal=renewal_info(**renewal))

    assert await _rows(pg_engine, STATE) == [state]


async def test_turning_renewal_back_on_clears_the_cancel(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)
    off = renewal_info(autoRenewStatus=0)
    await _notify(apple, user_id, "DID_CHANGE_RENEWAL_STATUS", 2, renewal=off)

    await _notify(apple, user_id, "DID_CHANGE_RENEWAL_STATUS", 3)

    assert await _rows(pg_engine, STATE) == [("active", False, False, None)]


async def test_a_phone_with_an_old_purchase_cannot_end_a_grace_period(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)
    grace = renewal_info(gracePeriodExpiresDate=ms(ENDS))
    await _notify(apple, user_id, "DID_FAIL_TO_RENEW", 2, 4, renewal=grace)
    lapsed = _bought(user_id, 3, expiresDate=ms(NOW - timedelta(hours=1)))

    recorded = await purchases.record_purchase(user_id, apple.sign(lapsed))

    assert recorded.outcome is ApplePurchaseOutcome.ACTIVE
    assert await _rows(pg_engine, STATE) == [("active", False, True, None)]


async def test_restoring_on_another_account_names_the_one_that_has_it(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    buyer, other = await make_user(new_object_id()), await make_user(new_object_id())
    signed = apple.sign(_bought(buyer))
    await purchases.record_purchase(buyer, signed)

    recorded = await purchases.record_purchase(other, signed)

    assert recorded.outcome is ApplePurchaseOutcome.BELONGS_TO_OTHER_ACCOUNT
    assert recorded.other_account is not None and "***@" in recorded.other_account
    assert await _rows(pg_engine, "SELECT user_id FROM subscriptions") == [(buyer,)]


async def test_a_purchase_gaia_never_heard_of_reaches_its_buyer_from_another_accounts_phone(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple, captured: MagicMock
) -> None:
    """The phone then finishes it with Apple, so this call is the last time it is handed over."""
    buyer, signed_in = await make_user(new_object_id()), await make_user(new_object_id())

    recorded = await purchases.record_purchase(signed_in, apple.sign(_bought(buyer)))

    assert recorded.outcome is ApplePurchaseOutcome.BELONGS_TO_OTHER_ACCOUNT
    assert await _rows(pg_engine, "SELECT user_id, status FROM subscriptions") == [
        (buyer, "active")
    ]
    billing = DodoPaymentService()
    with patch.object(billing, "get_plans", AsyncMock(return_value=[])):
        assert (await billing.get_user_subscription_status(buyer)).plan_type is PlanType.PRO
        assert (await billing.get_user_subscription_status(signed_in)).plan_type is PlanType.FREE
    assert captured.written.await_args_list == [call(buyer)]


@pytest.mark.parametrize("token", [None, str(account_token("6812f0b3c9a14e2b7d5a9fff"))])
async def test_a_purchase_naming_no_living_account_goes_to_the_phone_that_holds_it(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple, token: str | None
) -> None:
    """Bought from the App Store page, or by an account since deleted."""
    user_id = await make_user(new_object_id())

    before = await _notify(apple, user_id, "SUBSCRIBED", 1, appAccountToken=token)
    recorded = await purchases.record_purchase(
        user_id, apple.sign(_bought(user_id, 2, appAccountToken=token))
    )

    assert before is WebhookProcessingStatus.IGNORED
    assert recorded.outcome is ApplePurchaseOutcome.ACTIVE
    assert await _rows(pg_engine, "SELECT user_id FROM subscriptions") == [(user_id,)]


async def test_a_sandbox_purchase_unlocks_pro_and_is_no_revenue(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple, captured: MagicMock
) -> None:
    user_id = await make_user(new_object_id())

    await _notify(apple, user_id, "SUBSCRIBED", 1, environment="Sandbox")

    assert await _rows(pg_engine, "SELECT status, is_test_purchase FROM subscriptions") == [
        ("active", True)
    ]
    captured.assert_not_called()
    captured.tracked.assert_not_called()
    await _notify(apple, user_id, "REFUND", 2, status=5, environment="Sandbox")
    paid = "SELECT count(*) FROM outbox WHERE effect = 'paid_person_sync'"
    assert await _rows(pg_engine, paid) == [(0,)]


async def test_a_family_members_share_unlocks_nothing(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    shared = _bought(user_id, inAppOwnershipType="FAMILY_SHARED")

    recorded = await purchases.record_purchase(user_id, apple.sign(shared))

    assert recorded.outcome is ApplePurchaseOutcome.NOT_ACTIVE
    assert await _rows(pg_engine, "SELECT id FROM subscriptions") == []


async def test_someone_already_paying_on_the_web_is_not_sent_to_apple(
    make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    prepared = await purchases.prepare_purchase(user_id, PlanDuration.YEARLY)
    assert (prepared.product_id, prepared.account_token) == (YEARLY, account_token(user_id))
    await payment_webhook_service.process_webhook(_delivery(user_id), "wh_web")

    with pytest.raises(HTTPException) as refused:
        await purchases.prepare_purchase(user_id, PlanDuration.YEARLY)

    assert (refused.value.status_code, refused.value.detail) == (409, "Active subscription exists")


async def test_the_status_says_who_charges_how_much_and_that_two_do(
    make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await payment_webhook_service.process_webhook(_delivery(user_id), "wh_web")
    await _notify(apple, user_id, "SUBSCRIBED", 1, price=2999000, currency="INR")

    # The root conftest pins the shared instance's status to a free plan.
    billing = DodoPaymentService()
    with patch.object(billing, "get_plans", AsyncMock(return_value=[])):
        status = await billing.get_user_subscription_status(user_id)

    assert (status.seller, status.also_paying) == (Seller.APPLE, Seller.DODO)
    assert status.price == SubscriptionPrice(
        amount=299900, currency="INR", billing_cycle=PlanDuration.MONTHLY
    )


@pytest.mark.parametrize(
    ("ending", "stays"), [(Seller.DODO, Seller.APPLE), (Seller.APPLE, Seller.DODO)]
)
@pytest.mark.parametrize("newer", list(Seller))
async def test_someone_who_ended_one_of_two_is_shown_the_one_that_goes_on(
    make_user: MakeUser, apple: FakeApple, ending: Seller, stays: Seller, newer: Seller
) -> None:
    """Regression: the screen kept saying they pay twice, and offered the same cancel again."""
    user_id = await make_user(new_object_id())
    web = _delivery(user_id, is_ending=ending is Seller.DODO)
    renews = renewal_info(autoRenewStatus=0 if ending is Seller.APPLE else 1)
    if newer is Seller.APPLE:
        await payment_webhook_service.process_webhook(web, "wh_web")
    await _notify(apple, user_id, "SUBSCRIBED", 1, renewal=renews)
    if newer is Seller.DODO:
        await payment_webhook_service.process_webhook(web, "wh_web")

    # The web row carries 3000 a month; what GAIA tells a web buyer is the catalogue's price.
    on_the_web = PlanResponse(
        id="plan-pro",
        name="Pro",
        plan_type=PlanTier.PRO,
        dodo_product_id="pdt_pro",
        amount=2900,
        currency="USD",
        duration=PlanDuration.MONTHLY,
        max_users=None,
        features=[],
        is_active=True,
        created_at=NOW,
        updated_at=NOW,
    )
    billing = DodoPaymentService()
    with (
        patch.object(billing, "get_plans", AsyncMock(return_value=[on_the_web])),
        patch.object(billing, "get_payment_history", AsyncMock(return_value=[])),
    ):
        status = await billing.get_user_subscription_status(user_id)
        details = await billing.get_subscription_details(user_id)

    assert (status.seller, status.also_paying) == (stays, None)
    assert status.subscription is not None
    assert not status.subscription.cancel_at_next_billing_date
    assert (details.seller, details.cancel_at_next_billing_date) == (stays, False)
    assert details.amount == (3399 if stays is Seller.APPLE else 2900)


async def test_gaia_never_tries_to_cancel_what_apple_sold(
    make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)

    for manage in (payment_service.cancel_subscription, payment_service.get_customer_portal_url):
        with pytest.raises(HTTPException, match="Apple manages this") as refused:
            await manage(user_id)
        assert refused.value.status_code == 409


async def test_nothing_apple_is_answered_where_pro_is_not_sold_through_it(
    make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    signed = apple.sign(_bought(user_id))

    with patch.object(products.settings, "APPLE_APP_ID", None):
        for refused in (
            purchases.prepare_purchase(user_id, PlanDuration.MONTHLY),
            purchases.record_purchase(user_id, signed),
            purchases.process_notification(signed),
        ):
            with pytest.raises(HTTPException) as answer:
                await refused
            assert (answer.value.status_code, answer.value.detail) == (
                404,
                "Pro is not sold in the app here",
            )


LEDGER = (
    "SELECT event_type, status, message, subscription_id, user_id, payment_id, amount_minor, currency,"
    " occurred_at FROM processed_webhooks ORDER BY occurred_at"
)


async def test_the_ledger_keeps_what_each_notification_was_about_and_money_only_when_paid(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())

    await _notify(apple, user_id, "SUBSCRIBED", 1)
    await _notify(
        apple, user_id, "DID_CHANGE_RENEWAL_STATUS", 2, renewal=renewal_info(autoRenewStatus=0)
    )

    about = ("2000000001", user_id)
    assert await _rows(pg_engine, LEDGER) == [
        (
            "SUBSCRIBED",
            "processed",
            "Subscription activated",
            *about,
            "2000000009",
            3399,
            "USD",
            NOW + timedelta(minutes=1),
        ),
        (
            "DID_CHANGE_RENEWAL_STATUS",
            "processed",
            "Subscription cancelled",
            *about,
            None,
            None,
            None,
            NOW + timedelta(minutes=2),
        ),
    ]


async def test_what_is_about_no_purchase_gaia_sold_is_acknowledged_and_changes_nothing(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1, inAppOwnershipType="FAMILY_SHARED")
    await _notify(apple, user_id, "SUBSCRIBED", 2, appAccountToken=None)
    test_ping = notice(
        apple, "TEST", uuid="ping", signedTransactionInfo=None, signedRenewalInfo=None
    )
    await purchases.process_notification(test_ping)

    told = await _rows(
        pg_engine, "SELECT status, message FROM processed_webhooks ORDER BY message, webhook_id"
    )
    assert told == [
        ("ignored", "No GAIA account behind this purchase"),
        ("ignored", "Not about a purchase GAIA sells"),
        ("ignored", "Not about a purchase GAIA sells"),
    ]
    assert await _rows(pg_engine, "SELECT id FROM subscriptions") == []


async def test_the_answer_to_apple_names_the_subscription_and_refreshes_its_owners_workspace(
    make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    signed = notice(apple, "SUBSCRIBED", 1, signedTransactionInfo=apple.sign(_bought(user_id, 1)))

    with patch("app.services.payments.webhook_delivery.schedule_account_sync") as sync:
        answer = await purchases.process_notification(signed)

    assert (answer.event_type, answer.status, answer.message, answer.subscription_id) == (
        "SUBSCRIBED",
        WebhookProcessingStatus.PROCESSED,
        "Subscription activated",
        "2000000001",
    )
    sync.assert_called_once_with(user_id)


async def test_a_phone_is_told_its_expired_purchase_is_not_active_and_ends_nothing(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple, captured: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    past = _bought(
        user_id, purchaseDate=ms(NOW - timedelta(days=60)), expiresDate=ms(NOW - timedelta(days=30))
    )

    recorded = await purchases.record_purchase(user_id, apple.sign(past))

    assert recorded.outcome is ApplePurchaseOutcome.NOT_ACTIVE
    assert await _rows(pg_engine, "SELECT id FROM subscriptions") == []
    captured.dropped.assert_not_awaited()


async def test_a_confirmed_purchase_drops_the_plan_the_buyer_was_read_as(
    make_user: MakeUser, apple: FakeApple, captured: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await purchases.record_purchase(user_id, apple.sign(_bought(user_id)))
    captured.dropped.assert_awaited_once_with(user_id)


async def test_a_yearly_plan_that_starts_at_the_renewal_is_what_the_status_then_says(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)
    await _notify(
        apple,
        user_id,
        "DID_RENEW",
        2,
        productId=YEARLY,
        price=339_990,
        purchaseDate=ms(ENDS),
        expiresDate=ms(ENDS + timedelta(days=365)),
    )

    catalogue = [
        MagicMock(plan_type=tier, duration=cycle, dodo_product_id="web")
        for tier, cycle in (
            (PlanTier.ENTERPRISE, PlanDuration.YEARLY),
            (PlanTier.PRO, PlanDuration.MONTHLY),
            (PlanTier.PRO, PlanDuration.YEARLY),
        )
    ]
    billing = DodoPaymentService()
    with (
        patch.object(billing, "get_plans", AsyncMock(return_value=catalogue)),
        patch("app.services.payments.payment_service.UserSubscriptionStatus") as status,
    ):
        await billing.get_user_subscription_status(user_id)

    said = status.call_args.kwargs
    assert said["current_plan"] is catalogue[2]
    assert said["price"] == SubscriptionPrice(
        amount=33_999, currency="USD", billing_cycle=PlanDuration.YEARLY
    )
    assert (said["seller"], said["also_paying"]) == (Seller.APPLE, None)
    period = "SELECT product_id, subscription_period_interval FROM subscriptions"
    assert await _rows(pg_engine, period) == [(YEARLY, "Year")]


async def test_a_change_of_cycle_waiting_for_the_renewal_is_said_before_it_happens(
    make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    to_yearly = renewal_info(autoRenewProductId=YEARLY)
    await _notify(apple, user_id, "SUBSCRIBED", 1, renewal=to_yearly)

    billing = DodoPaymentService()
    with patch.object(billing, "get_plans", AsyncMock(return_value=[])):
        status = await billing.get_user_subscription_status(user_id)

    assert status.next_billing_cycle is PlanDuration.YEARLY


async def test_one_first_heard_of_after_its_renewal_was_turned_off_is_set_to_end(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    off = renewal_info(autoRenewStatus=0)

    await _notify(apple, user_id, "SUBSCRIBED", 1, renewal=off)

    assert await _rows(pg_engine, STATE) == [("active", True, False, None)]


async def test_the_paid_state_is_owed_for_the_seller_that_charged(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)
    await _notify(apple, user_id, "REFUND", 2, status=5)

    owed = (
        "SELECT payload->>'seller', payload->>'subscription_id' FROM outbox"
        " WHERE effect = 'paid_person_sync'"
    )
    assert await _rows(pg_engine, owed) == [("apple", "2000000001")]


async def test_a_sandbox_purchase_drops_the_plan_its_buyer_was_read_as(
    make_user: MakeUser, apple: FakeApple, captured: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1, environment="Sandbox")
    captured.written.assert_awaited_once_with(user_id)


NEXT_ENDS = ms(ENDS + timedelta(days=30))
NEXT = {"purchaseDate": ms(ENDS), "expiresDate": NEXT_ENDS}
MOVES = "SELECT user_id, payload->>'sync' FROM outbox WHERE payload->>'sync' = 'pause'"


@pytest.mark.parametrize("lapse_reported", [True, False])
async def test_buying_again_on_a_second_account_moves_the_subscription_there(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple, lapse_reported: bool
) -> None:
    """Apple keeps one subscription per Apple Account, so the old row is the one that comes back."""
    first, second = await make_user(new_object_id()), await make_user(new_object_id())
    await _notify(apple, first, "SUBSCRIBED", 1)
    if lapse_reported:
        await _notify(apple, first, "EXPIRED", 2, status=2)

    recorded = await purchases.record_purchase(
        second, apple.sign(_bought(second, 60 * 24 * 31, **NEXT))
    )

    assert recorded.outcome is ApplePurchaseOutcome.ACTIVE
    assert await _rows(pg_engine, "SELECT user_id, status FROM subscriptions") == [
        (second, "active")
    ]
    assert await _rows(pg_engine, MOVES) == [(first, "pause")]
    welcomed = (
        f"SELECT count(*) FROM outbox WHERE user_id = '{second}' AND payload->>'sync' = 'resume'"  # noqa: S608 -- an id this test made
    )
    assert await _rows(pg_engine, welcomed) == [(1,)]


async def test_a_refund_of_the_first_accounts_purchase_does_not_move_it_back(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    first, second = await make_user(new_object_id()), await make_user(new_object_id())
    await _notify(apple, first, "SUBSCRIBED", 1)
    await _notify(apple, first, "EXPIRED", 2, status=2)
    await purchases.record_purchase(second, apple.sign(_bought(second, 3, **NEXT)))
    await _notify(
        apple, second, "EXPIRED", 4, status=2, purchaseDate=ms(ENDS), expiresDate=NEXT_ENDS
    )

    await _notify(apple, first, "REFUND", 5, status=5)

    assert await _rows(pg_engine, "SELECT user_id FROM subscriptions") == [(second,)]
    told = "SELECT user_id FROM processed_webhooks WHERE event_type = 'REFUND'"
    assert await _rows(pg_engine, told) == [(second,)]


@pytest.mark.parametrize(
    "left_over",
    [
        ("DID_FAIL_TO_RENEW", 4, {"gracePeriodExpiresDate": ms(ENDS)}),
        ("DID_CHANGE_RENEWAL_STATUS", 1, {"autoRenewStatus": 0}),
        ("DID_CHANGE_RENEWAL_PREF", 1, {"autoRenewProductId": YEARLY}),
    ],
    ids=["a grace period", "a cancel", "a change of cycle"],
)
@pytest.mark.parametrize("ended", [True, False])
async def test_a_newly_paid_period_drops_what_was_said_about_the_last_one(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    apple: FakeApple,
    left_over: tuple[str, int, dict[str, object]],
    ended: bool,
) -> None:
    """The phone reports it before Apple does, and used to leave "your last payment failed" up."""
    kind, status, renewal = left_over
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)
    await _notify(apple, user_id, kind, 2, status, renewal=renewal_info(**renewal))
    if ended:
        await _notify(apple, user_id, "EXPIRED", 3, status=2)

    await purchases.record_purchase(user_id, apple.sign(_bought(user_id, 4, **NEXT)))

    assert await _rows(pg_engine, STATE) == [("active", False, False, None)]


async def test_restoring_the_same_period_keeps_the_cancel(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)
    off = renewal_info(autoRenewStatus=0)
    await _notify(apple, user_id, "DID_CHANGE_RENEWAL_STATUS", 2, renewal=off)

    await purchases.record_purchase(user_id, apple.sign(_bought(user_id, 3)))

    assert await _rows(pg_engine, STATE) == [("active", True, False, None)]


async def test_a_renewal_the_phone_reports_first_is_counted_once(
    make_user: MakeUser, apple: FakeApple, captured: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)
    captured.tracked.reset_mock()

    await purchases.record_purchase(user_id, apple.sign(_bought(user_id, 2, **NEXT)))
    await purchases.record_purchase(user_id, apple.sign(_bought(user_id, 3, **NEXT)))
    await _notify(apple, user_id, "DID_RENEW", 4, purchaseDate=ms(ENDS), expiresDate=NEXT_ENDS)

    [renewed] = captured.tracked.call_args_list
    assert renewed.args[1].event == "subscription:renewed"


@pytest.mark.parametrize(
    ("ending", "owed"),
    [
        (("EXPIRED", 2, "Production"), 1),
        (("REFUND", 5, "Production"), 0),
        (("DID_FAIL_TO_RENEW", 3, "Production"), 0),
        (("EXPIRED", 2, "Sandbox"), 0),
    ],
)
async def test_only_a_real_subscription_that_ran_out_owes_the_word_that_it_ended(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    apple: FakeApple,
    ending: tuple[str, int, str],
    owed: int,
) -> None:
    kind, status, environment = ending
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1, environment=environment)

    await _notify(apple, user_id, kind, 2, status=status, environment=environment)

    counted = "SELECT count(*) FROM outbox WHERE effect = 'apple_ended_email'"
    assert await _rows(pg_engine, counted) == [(owed,)]


async def test_apple_reporting_the_move_first_stops_the_first_accounts_work(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    first, second = await make_user(new_object_id()), await make_user(new_object_id())
    await _notify(apple, first, "SUBSCRIBED", 1)

    await _notify(
        apple, second, "SUBSCRIBED", 60 * 24 * 31, purchaseDate=ms(ENDS), expiresDate=NEXT_ENDS
    )

    assert await _rows(pg_engine, "SELECT user_id, status FROM subscriptions") == [
        (second, "active")
    ]
    assert await _rows(pg_engine, MOVES) == [(first, "pause")]


@pytest.mark.parametrize(
    ("signed", "status", "message"),
    [
        (NOW, WebhookProcessingStatus.DEFERRED, "Subscription not activated yet"),
        (NOW - timedelta(days=20), WebhookProcessingStatus.ABANDONED, "Subscription not found"),
    ],
)
async def test_an_ending_that_arrives_before_the_purchase_is_asked_for_again_only_while_fresh(
    make_user: MakeUser,
    apple: FakeApple,
    signed: datetime,
    status: WebhookProcessingStatus,
    message: str,
) -> None:
    user_id = await make_user(new_object_id())
    ended = _bought(user_id, signedDate=ms(signed))

    answer = await purchases.process_notification(
        notice(apple, "EXPIRED", 2, signedTransactionInfo=apple.sign(ended))
    )

    assert (answer.status, answer.message) == (status, message)


async def test_a_second_account_named_within_a_paid_period_does_not_take_it(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    """The first account's month is not over, so the plan stays there until it is."""
    first, second = await make_user(new_object_id()), await make_user(new_object_id())
    await _notify(apple, first, "SUBSCRIBED", 1)

    recorded = await purchases.record_purchase(second, apple.sign(_bought(second, 2)))

    assert recorded.outcome is ApplePurchaseOutcome.BELONGS_TO_OTHER_ACCOUNT
    assert await _rows(pg_engine, "SELECT user_id, status FROM subscriptions") == [
        (first, "active")
    ]


async def test_a_period_apple_made_longer_is_not_a_renewal(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple, captured: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1)
    captured.tracked.reset_mock()

    await purchases.record_purchase(user_id, apple.sign(_bought(user_id, 2, expiresDate=NEXT_ENDS)))

    until = "SELECT next_billing_date FROM subscriptions"
    assert await _rows(pg_engine, until) == [(ENDS + timedelta(days=30),)]
    said = [event.args[1].event for event in captured.tracked.call_args_list]
    assert "subscription:renewed" not in said


async def test_a_test_purchase_owes_nothing_but_the_work_pro_turns_on(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    for minute, (kind, status) in enumerate((("SUBSCRIBED", 1), ("EXPIRED", 2)), start=1):
        await _notify(apple, user_id, kind, minute, status=status, environment="Sandbox")

    owed = "SELECT DISTINCT effect FROM outbox ORDER BY effect"
    assert await _rows(pg_engine, owed) == [
        ("inbox_desk_provision",),
        ("subscription_workflow_sync",),
    ]


async def test_a_real_plan_is_shown_managed_and_counted_before_a_newer_test_one(
    make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await payment_webhook_service.process_webhook(_delivery(user_id), "wh_web")
    await _notify(apple, user_id, "SUBSCRIBED", 1, environment="Sandbox")

    billing = DodoPaymentService()
    with patch.object(billing, "get_plans", AsyncMock(return_value=[])):
        status = await billing.get_user_subscription_status(user_id)

    assert (status.seller, status.also_paying) == (Seller.DODO, None)


async def test_a_real_payment_that_failed_is_not_hidden_by_a_test_purchase_that_ended(
    make_user: MakeUser, apple: FakeApple
) -> None:
    """The plan page must still say Fix payment, and the portal must still open."""
    user_id = await make_user(new_object_id())
    await payment_webhook_service.process_webhook(_delivery(user_id), "wh_web")
    held = _delivery(user_id, "subscription.on_hold")
    held["timestamp"] = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    await payment_webhook_service.process_webhook(held, "wh_held")
    await _notify(apple, user_id, "SUBSCRIBED", 1, environment="Sandbox")
    await _notify(apple, user_id, "EXPIRED", 2, status=2, environment="Sandbox")

    status = await DodoPaymentService().get_user_subscription_status(user_id)

    assert status.latest_subscription is not None
    assert (status.latest_subscription.seller, status.latest_subscription.status) == (
        Seller.DODO,
        "on_hold",
    )


async def test_someone_with_only_a_test_purchase_can_still_buy_for_real(
    make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    await _notify(apple, user_id, "SUBSCRIBED", 1, environment="Sandbox")

    assert (await purchases.prepare_purchase(user_id, PlanDuration.MONTHLY)).product_id


async def test_several_seats_bought_at_once_give_one_account_pro_and_are_reported(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    """Whoever paid is not left without Pro; the seats nobody can use are for a person to sort out."""
    user_id = await make_user(new_object_id())
    with patch.object(purchases, "log") as logged:
        await _notify(apple, user_id, "SUBSCRIBED", 1, quantity=2)
        await _notify(apple, user_id, "DID_CHANGE_RENEWAL_STATUS", 2)

    seats = "SELECT user_id, status, quantity FROM subscriptions"
    assert await _rows(pg_engine, seats) == [(user_id, "active", 2)]
    [reported] = logged.error.call_args_list
    assert reported.kwargs == {
        "subscription_id": "2000000001",
        "quantity": 2,
        "user_id": user_id,
    }


async def _erase(user_id: str) -> None:
    """Erase the account's Postgres rows as the job does; the other stores hold nothing here."""
    account = present(await user_repository.get(user_id))
    with (
        patch.object(erase, "STEPS", ()),
        patch.object(erase, "delete_redis_keys", AsyncMock()),
    ):
        await erase.erase_account(account)


@pytest.mark.regression
@pytest.mark.parametrize("ended_by", [None, ("REFUND", 5), ("EXPIRED", 2)])
async def test_a_purchase_an_erased_account_used_gives_nobody_pro_again(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    apple: FakeApple,
    ended_by: tuple[str, int] | None,
) -> None:
    erased = await make_user(new_object_id())
    await _notify(apple, erased, "SUBSCRIBED", 1)
    if ended_by is not None:
        await _notify(apple, erased, ended_by[0], 2, status=ended_by[1])
    await _erase(erased)
    joined = await make_user(new_object_id())

    restored = await purchases.record_purchase(joined, apple.sign(_bought(erased, 3)))
    renamed = await _notify(apple, joined, "SUBSCRIBED", 4)

    assert restored.outcome is ApplePurchaseOutcome.NOT_ACTIVE
    assert renamed is WebhookProcessingStatus.IGNORED
    kept = await _rows(
        pg_engine, "SELECT message FROM processed_webhooks WHERE webhook_id = 'notice-SUBSCRIBED-4'"
    )
    assert kept == [("The account that had this purchase was erased",)]
    assert await _rows(pg_engine, "SELECT user_id FROM subscriptions") == []


async def test_a_period_paid_after_the_account_was_erased_goes_to_the_phone_that_holds_it(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    erased = await make_user(new_object_id())
    await _notify(apple, erased, "SUBSCRIBED", 1)
    await _erase(erased)
    joined = await make_user(new_object_id())

    recorded = await purchases.record_purchase(joined, apple.sign(_bought(erased, 2, **NEXT)))
    again = await purchases.record_purchase(joined, apple.sign(_bought(erased, 3)))

    assert recorded.outcome is ApplePurchaseOutcome.ACTIVE
    assert again.outcome is ApplePurchaseOutcome.ACTIVE
    assert await _rows(pg_engine, "SELECT user_id, next_billing_date FROM subscriptions") == [
        (joined, ENDS + timedelta(days=30))
    ]


@pytest.mark.regression
async def test_a_purchase_refunded_after_its_account_was_erased_stays_refused(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    """The period renewed after the erasure, so only the refund says it is over."""
    erased = await make_user(new_object_id())
    await _notify(apple, erased, "SUBSCRIBED", 1)
    await _erase(erased)
    joined = await make_user(new_object_id())

    refunded = await _notify(
        apple, erased, "REFUND", 2, status=5, purchaseDate=ms(ENDS), expiresDate=NEXT_ENDS
    )
    restored = await purchases.record_purchase(joined, apple.sign(_bought(erased, 1, **NEXT)))

    assert refunded is WebhookProcessingStatus.IGNORED
    assert restored.outcome is ApplePurchaseOutcome.NOT_ACTIVE
    assert await _rows(pg_engine, "SELECT user_id FROM subscriptions") == []


async def test_what_an_erased_account_leaves_of_its_purchase_names_nobody(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    erased = await make_user(new_object_id())
    await _notify(apple, erased, "SUBSCRIBED", 1)

    await _erase(erased)

    assert await _rows(pg_engine, "SELECT * FROM spent_apple_purchases") == [("2000000001", NOW)]


@pytest.mark.regression
async def test_a_refund_reported_while_a_phone_restores_the_purchase_ends_it(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    """The refund came between the restore's look at what is spent and its write, and was lost."""
    erased, joined = await make_user(new_object_id()), await make_user(new_object_id())
    await _erase(erased)
    looked, resume = asyncio.Event(), asyncio.Event()
    is_spent = purchases._is_spent

    async def pause_after_looking(purchase: ApplePurchase) -> bool:
        spent = await is_spent(purchase)
        if not looked.is_set():
            looked.set()
            await resume.wait()
        return spent

    async def waits_or_is_done() -> bool:
        waiting = (
            "SELECT 1 FROM pg_locks JOIN pg_stat_activity USING (pid)"
            " WHERE datname = current_database() AND locktype = 'advisory' AND NOT granted"
        )
        return refund.done() or bool(await _rows(pg_engine, waiting))

    with patch.object(purchases, "_is_spent", pause_after_looking):
        restore = asyncio.create_task(
            purchases.record_purchase(joined, apple.sign(_bought(erased, 1)))
        )
        await looked.wait()
        refund = asyncio.create_task(_notify(apple, erased, "REFUND", 2, status=5))
        await until(waits_or_is_done, "the refund is taken or waits for the restore")
        resume.set()
        await asyncio.gather(restore, refund)

    assert await _rows(pg_engine, "SELECT status FROM subscriptions") == [("cancelled",)]
