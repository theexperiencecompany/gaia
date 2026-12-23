"""Guest checkout: pay first, claim the subscription with the browser's token after sign-up.

Dodo is a small stateful fake (it copies checkout metadata onto the subscription, as the
real one does); the ownership rule and the shared activation path run for real.
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_urlsafe
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException
import pytest

from app.config.settings import settings
from app.models.payment_models import (
    CheckoutSource,
    GuestCheckoutResponse,
    PaymentVerificationResponse,
    PlanDuration,
    SubscriptionDocument,
    SubscriptionStatus,
)
from app.models.webhook_models import DodoSubscriptionData
from app.services.payments import guest_checkout, guest_claim_link
from app.services.payments.payment_service import payment_service
from app.services.payments.subscription_events import resolve_subscription_owner
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import PaymentSucceeded

SERVICE_MODULE = "app.services.payments.payment_service"
GUEST_MODULE = "app.services.payments.guest_checkout"
ANALYTICS_MODULE = "app.services.payments.payment_analytics"
EVENTS_MODULE = "app.services.payments.subscription_events"

USER_ID = "507f1f77bcf86cd799439011"
OTHER_USER_ID = "507f1f77bcf86cd799439012"
SUBSCRIPTION_ID = "sub_guest"
SESSION_ID = "cks_guest"
PAYMENT_ID = "pay_1"
DISCOUNT = "LAUNCH20"
UNAVAILABLE = "Checkout is unavailable right now"


class _RemoteSubscription:
    """The SDK's Subscription, as far as the claim reads it."""

    def __init__(self, metadata: dict[str, str], status: str = "active") -> None:
        self.subscription_id = SUBSCRIPTION_ID
        self.metadata = metadata
        self.status = status

    def model_dump(self, *, mode: str = "python") -> dict[str, Any]:
        return {
            "subscription_id": self.subscription_id,
            "product_id": "prod_pro",
            "customer": {"customer_id": "cus_1", "email": "payer@example.com", "name": "Payer"},
            "billing": {"country": "US"},
            "status": self.status,
            "currency": "USD",
            "quantity": 1,
            "recurring_pre_tax_amount": 3000,
            "payment_frequency_count": 1,
            "payment_frequency_interval": "Month",
            "subscription_period_count": 1,
            "subscription_period_interval": "Month",
            "created_at": "2026-12-01T00:00:00Z",
            "metadata": self.metadata,
        }


class _RemotePayment:
    """The SDK's Payment for the first charge; its metadata still names no user."""

    def __init__(self, subscription_id: str) -> None:
        self.subscription_id = subscription_id

    def model_dump(self, *, mode: str = "python") -> dict[str, Any]:
        # The SDK dumps datetimes as datetimes in python mode; the webhook model wants JSON.
        assert mode == "json"
        return {
            "payment_id": PAYMENT_ID,
            "subscription_id": self.subscription_id,
            "business_id": "biz",
            "brand_id": "brand",
            "customer": {"customer_id": "cus_1", "email": "payer@example.com", "name": "Payer"},
            "billing": {"country": "US"},
            "currency": "USD",
            "total_amount": 3000,
            "settlement_amount": 3000,
            "settlement_currency": "USD",
            "created_at": "2026-12-01T00:00:00Z",
            "metadata": {"guest_claim_hash": "abc"},
        }


class _FakeDodo:
    """One checkout session: created, maybe paid, its metadata carried to the subscription."""

    def __init__(self) -> None:
        self.created: dict[str, Any] = {}
        self.paid = True
        self.checkout_url: str | None = "https://dodo.test/cks_guest"
        self.subscription_status = "active"
        self.subscription = _RemoteSubscription({})
        self.checkout_sessions = SimpleNamespace(create=self._create, retrieve=self._session)
        self.payments = SimpleNamespace(
            retrieve={PAYMENT_ID: _RemotePayment(SUBSCRIPTION_ID)}.__getitem__
        )
        self.subscriptions = SimpleNamespace(retrieve=self._subscription, update=self._update)

    def _create(self, **params: Any) -> SimpleNamespace:
        self.created = params
        self.subscription = _RemoteSubscription(dict(params["metadata"]), self.subscription_status)
        return SimpleNamespace(session_id=SESSION_ID, checkout_url=self.checkout_url)

    def _session(self, session_id: str) -> SimpleNamespace:
        assert session_id == SESSION_ID
        return SimpleNamespace(
            payment_id=PAYMENT_ID if self.paid else None,
            payment_status="succeeded" if self.paid else None,
        )

    def _subscription(self, subscription_id: str) -> _RemoteSubscription:
        assert subscription_id == SUBSCRIPTION_ID
        return self.subscription

    def _update(self, subscription_id: str, *, metadata: dict[str, str]) -> _RemoteSubscription:
        assert subscription_id == SUBSCRIPTION_ID
        self.subscription = _RemoteSubscription(metadata, self.subscription_status)
        return self.subscription


@pytest.fixture
def dodo() -> Iterator[_FakeDodo]:
    fake = _FakeDodo()
    plans = {
        PlanDuration.MONTHLY: SimpleNamespace(dodo_product_id="prod_pro"),
        PlanDuration.YEARLY: SimpleNamespace(dodo_product_id="prod_pro_yearly"),
    }
    with (
        patch.object(payment_service, "client", fake, create=True),
        patch.object(payment_service, "get_pro_plan", AsyncMock(side_effect=plans.__getitem__)),
        patch(f"{GUEST_MODULE}.settings.PAYWALL_DISCOUNT_CODE", DISCOUNT),
    ):
        yield fake


class _ClaimLock:
    """The cross-replica lock, as the claim uses it: what was locked for how long, and whether it was won."""

    def __init__(self) -> None:
        self.taken: list[tuple[str, dict[str, float]]] = []
        self.won = True

    def __call__(self, key: str, **timing: float) -> "_ClaimLock":
        self.taken.append((key, timing))
        return self

    @asynccontextmanager
    async def hold(self) -> AsyncIterator[bool]:
        yield self.won


@pytest.fixture(autouse=True)
def claim_lock() -> Iterator[_ClaimLock]:
    lock = _ClaimLock()
    with patch(f"{GUEST_MODULE}.DistributedLock", lock):
        yield lock


@pytest.fixture
def audited() -> Iterator[MagicMock]:
    with patch(f"{GUEST_MODULE}.log.audit") as audit:
        yield audit


@pytest.fixture(autouse=True)
def link_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EMAIL_UNSUBSCRIBE_SECRET", "test-link-secret")


def _emailed_token() -> str:
    [token] = parse_qs(urlsplit(guest_claim_link.build_guest_claim_url(PAYMENT_ID)).query)["claim"]
    return token


@pytest.fixture(autouse=True)
def plan_cache_drop() -> Iterator[AsyncMock]:
    with patch(f"{GUEST_MODULE}.invalidate_plan_cache", AsyncMock()) as drop:
        yield drop


@pytest.fixture(autouse=True)
def captured() -> Iterator[MagicMock]:
    with patch(f"{ANALYTICS_MODULE}.capture") as capture:
        yield capture


@pytest.fixture
def rows() -> Iterator[list[SubscriptionDocument]]:
    """Hold the user's active rows; applying an activation adds the one it would write."""
    held: list[SubscriptionDocument] = []

    async def _latest(user_id: str) -> SubscriptionDocument | None:
        return next((row for row in held if row.user_id == user_id), None)

    async def _apply(event: Any) -> None:
        owner = await resolve_subscription_owner(event.data)
        assert owner is not None
        held.append(_row(owner, event.data.subscription_id))

    with (
        patch(f"{SERVICE_MODULE}.subscription_repository") as service_repo,
        patch(f"{GUEST_MODULE}.subscription_repository") as guest_repo,
        patch(f"{SERVICE_MODULE}.apply_subscription_event", side_effect=_apply),
    ):
        service_repo.get_latest_active_for_user = _latest
        guest_repo.get_latest_active_for_user = _latest
        yield held


def _row(user_id: str, subscription_id: str) -> SubscriptionDocument:
    now = datetime.now(UTC)
    return SubscriptionDocument(
        dodo_subscription_id=subscription_id,
        user_id=user_id,
        product_id="prod_pro",
        status=SubscriptionStatus.ACTIVE,
        quantity=1,
        created_at=now,
        updated_at=now,
    )


async def _checkout() -> GuestCheckoutResponse:
    return await guest_checkout.create_guest_checkout(PlanDuration.MONTHLY, CheckoutSource.DEMO)


@pytest.mark.unit
class TestGuestCheckout:
    async def test_dodo_gets_the_tokens_hash_and_no_customer(self, dodo: _FakeDodo) -> None:
        checkout = await _checkout()

        assert (checkout.checkout_session_id, checkout.checkout_url) == (
            SESSION_ID,
            "https://dodo.test/cks_guest",
        )
        assert "customer" not in dodo.created
        assert checkout.claim_token not in str(dodo.created)
        assert dodo.created["metadata"] == {
            "product_id": "prod_pro",
            "guest_claim_hash": sha256(checkout.claim_token.encode()).hexdigest(),
            "source": "demo",
        }
        assert dodo.created["product_cart"] == [{"product_id": "prod_pro", "quantity": 1}]
        assert dodo.created["discount_code"] == DISCOUNT
        assert dodo.created["return_url"].endswith("/welcome")

    async def test_the_yearly_cycle_sells_the_yearly_plan(self, dodo: _FakeDodo) -> None:
        await guest_checkout.create_guest_checkout(PlanDuration.YEARLY, CheckoutSource.DEMO)

        assert dodo.created["product_cart"][0]["product_id"] == "prod_pro_yearly"

    async def test_every_claim_token_is_long_and_its_own(self, dodo: _FakeDodo) -> None:
        with patch(f"{GUEST_MODULE}.secrets.token_urlsafe", wraps=token_urlsafe) as mint:
            first, second = await _checkout(), await _checkout()

        assert first.claim_token != second.claim_token
        mint.assert_called_with(32)

    async def test_a_dodo_outage_is_a_502_that_hides_its_details(self, dodo: _FakeDodo) -> None:
        def _down(**_: Any) -> None:
            raise RuntimeError("internal provider detail")

        dodo.checkout_sessions.create = _down

        with pytest.raises(HTTPException) as refused:
            await _checkout()

        assert (refused.value.status_code, refused.value.detail) == (502, UNAVAILABLE)

    async def test_a_session_without_a_link_is_refused(self, dodo: _FakeDodo) -> None:
        dodo.checkout_url = None

        with pytest.raises(HTTPException) as refused:
            await _checkout()

        assert (refused.value.status_code, refused.value.detail) == (502, UNAVAILABLE)

    async def test_the_payer_claims_the_subscription_after_signing_up(
        self,
        dodo: _FakeDodo,
        rows: list[SubscriptionDocument],
        plan_cache_drop: AsyncMock,
        captured: MagicMock,
    ) -> None:
        checkout = await _checkout()

        result = await guest_checkout.claim_guest_checkout(
            USER_ID, checkout.checkout_session_id, checkout.claim_token
        )

        # The webhook had no user to count this charge for, so the claim does.
        captured.assert_called_once_with(
            UserId(USER_ID),
            PaymentSucceeded(
                payment_id=PAYMENT_ID,
                amount=30.0,
                currency="USD",
                amount_charged_pre_tax=30.0,
                currency_charged="USD",
                amount_usd_pre_tax=30.0,
            ),
        )
        assert result == PaymentVerificationResponse(
            payment_completed=True,
            subscription_id=SUBSCRIPTION_ID,
            message="Payment completed",
        )
        plan_cache_drop.assert_awaited_once_with(USER_ID)
        assert [row.user_id for row in rows] == [USER_ID]
        # Dodo knows the owner now, so renewals and cancels resolve without the token.
        assert dodo.subscription.metadata["user_id"] == USER_ID

    async def test_claiming_again_is_harmless(
        self, dodo: _FakeDodo, rows: list[SubscriptionDocument], captured: MagicMock
    ) -> None:
        checkout = await _checkout()
        claim = (USER_ID, checkout.checkout_session_id, checkout.claim_token)

        await guest_checkout.claim_guest_checkout(*claim)
        again = await guest_checkout.claim_guest_checkout(*claim)

        assert again.payment_completed
        captured.assert_called_once()
        assert dodo.subscription.metadata["user_id"] == USER_ID

    async def test_an_unpaid_checkout_is_not_complete(
        self, dodo: _FakeDodo, rows: list[SubscriptionDocument]
    ) -> None:
        checkout = await _checkout()
        dodo.paid = False

        result = await guest_checkout.claim_guest_checkout(
            USER_ID, checkout.checkout_session_id, checkout.claim_token
        )

        assert result == PaymentVerificationResponse(
            payment_completed=False, message="Checkout not paid yet"
        )
        assert rows == []

    async def test_a_paid_but_inactive_subscription_is_not_complete_yet(
        self,
        dodo: _FakeDodo,
        rows: list[SubscriptionDocument],
        plan_cache_drop: AsyncMock,
    ) -> None:
        dodo.subscription_status = "pending"
        checkout = await _checkout()

        result = await guest_checkout.claim_guest_checkout(
            USER_ID, checkout.checkout_session_id, checkout.claim_token
        )

        assert result == PaymentVerificationResponse(
            payment_completed=False, message="Subscription not active yet"
        )
        assert rows == []
        plan_cache_drop.assert_not_awaited()

    async def test_a_wrong_token_claims_nothing(
        self, dodo: _FakeDodo, rows: list[SubscriptionDocument], audited: MagicMock
    ) -> None:
        checkout = await _checkout()

        with pytest.raises(HTTPException) as refused:
            await guest_checkout.claim_guest_checkout(
                USER_ID, checkout.checkout_session_id, "not-the-token"
            )

        assert (refused.value.status_code, refused.value.detail) == (
            403,
            "This checkout cannot be claimed with that token",
        )
        audited.assert_called_once_with(
            "guest checkout claim refused", actor=USER_ID, reason="claim_token_mismatch"
        )
        assert rows == []
        assert "user_id" not in dodo.subscription.metadata

    async def test_a_second_account_cannot_take_a_claimed_subscription(
        self, dodo: _FakeDodo, rows: list[SubscriptionDocument]
    ) -> None:
        checkout = await _checkout()
        await guest_checkout.claim_guest_checkout(
            USER_ID, checkout.checkout_session_id, checkout.claim_token
        )

        with pytest.raises(HTTPException) as refused:
            await guest_checkout.claim_guest_checkout(
                OTHER_USER_ID, checkout.checkout_session_id, checkout.claim_token
            )

        assert (refused.value.status_code, refused.value.detail) == (
            409,
            "This checkout was already claimed by another account",
        )
        assert dodo.subscription.metadata["user_id"] == USER_ID

    async def test_the_emailed_link_claims_without_the_browser_that_paid(
        self, dodo: _FakeDodo, rows: list[SubscriptionDocument], captured: MagicMock
    ) -> None:
        await _checkout()

        result = await guest_checkout.claim_guest_checkout(USER_ID, None, _emailed_token())

        assert result.payment_completed
        assert [row.user_id for row in rows] == [USER_ID]
        assert dodo.subscription.metadata["user_id"] == USER_ID
        captured.assert_called_once()

    async def test_a_forged_or_browser_token_is_no_emailed_link(
        self, dodo: _FakeDodo, rows: list[SubscriptionDocument], audited: MagicMock
    ) -> None:
        checkout = await _checkout()

        for token in (checkout.claim_token, _emailed_token() + "x"):
            with pytest.raises(HTTPException) as refused:
                await guest_checkout.claim_guest_checkout(USER_ID, None, token)
            assert (refused.value.status_code, refused.value.detail) == (
                403,
                "This checkout cannot be claimed with that token",
            )
            audited.assert_called_with(
                "guest checkout claim refused", actor=USER_ID, reason="claim_link_invalid"
            )
        assert rows == []

    async def test_the_emailed_link_cannot_take_a_claimed_subscription(
        self, dodo: _FakeDodo, rows: list[SubscriptionDocument]
    ) -> None:
        checkout = await _checkout()
        await guest_checkout.claim_guest_checkout(
            USER_ID, checkout.checkout_session_id, checkout.claim_token
        )

        with pytest.raises(HTTPException) as refused:
            await guest_checkout.claim_guest_checkout(OTHER_USER_ID, None, _emailed_token())

        assert refused.value.status_code == 409
        assert dodo.subscription.metadata["user_id"] == USER_ID

    async def test_a_claim_already_running_elsewhere_changes_nothing(
        self, dodo: _FakeDodo, rows: list[SubscriptionDocument], claim_lock: _ClaimLock
    ) -> None:
        checkout = await _checkout()
        claim_lock.won = False

        with pytest.raises(HTTPException) as refused:
            await guest_checkout.claim_guest_checkout(
                USER_ID, checkout.checkout_session_id, checkout.claim_token
            )

        assert (refused.value.status_code, refused.value.detail) == (
            503,
            "This checkout is being claimed, try again in a moment",
        )
        timing = {
            "lease_seconds": 20,
            "acquire_timeout_seconds": 15,
            "renew_seconds": 5,
            "max_hold_seconds": 60,
        }
        assert claim_lock.taken == [(f"guest_claim:{SUBSCRIPTION_ID}", timing)]
        assert rows == []
        assert "user_id" not in dodo.subscription.metadata

    async def test_a_subscriber_cannot_claim_a_second_subscription(
        self, dodo: _FakeDodo, rows: list[SubscriptionDocument]
    ) -> None:
        checkout = await _checkout()
        rows.append(_row(USER_ID, "sub_existing"))

        with pytest.raises(HTTPException) as refused:
            await guest_checkout.claim_guest_checkout(
                USER_ID, checkout.checkout_session_id, checkout.claim_token
            )

        assert (refused.value.status_code, refused.value.detail) == (
            409,
            "This account already has an active subscription",
        )
        assert "user_id" not in dodo.subscription.metadata


@pytest.mark.unit
async def test_an_unclaimed_guest_subscription_is_never_given_to_the_payers_email() -> None:
    unclaimed = DodoSubscriptionData.model_validate(
        _RemoteSubscription({"guest_claim_hash": "abc"}).model_dump(mode="json")
    )
    with patch(f"{EVENTS_MODULE}.user_repository") as users:
        users.get_by_email = AsyncMock(return_value=SimpleNamespace(id=OTHER_USER_ID))

        assert await resolve_subscription_owner(unclaimed) is None
