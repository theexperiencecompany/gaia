"""Unit tests for the payments API endpoints.

Tests cover:
- GET /api/v1/payments/plans
- POST /api/v1/payments/subscriptions
- POST /api/v1/payments/verify-payment
- GET /api/v1/payments/subscription-status
- POST /api/v1/payments/webhooks/dodo
"""

from datetime import UTC, datetime
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

from fastapi import HTTPException
from httpx import AsyncClient
from prometheus_client import REGISTRY
import pytest

from app.config.deployment import DeploymentKind, baseline_profile
from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.models.apple_purchase_models import (
    ApplePurchaseOutcome,
    ApplePurchaseResponse,
    PreparedApplePurchase,
)
from app.models.payment_models import (
    CheckoutSource,
    CreateSubscriptionResponse,
    CustomerPortalLink,
    PaymentHistoryEntry,
    PaymentVerificationResponse,
    PlanDuration,
    PlanResponse,
    ProCheckout,
    Seller,
    SubscriptionDocument,
    SubscriptionStatus,
    UserSubscriptionStatus,
)
from app.models.webhook_models import PaymentDeliveryResult, WebhookProcessingStatus
from app.services.payments.apple.signed_data import (
    ApplePayloadUnreadable,
    AppleSignatureError,
    AppleVerificationUnavailable,
)
from app.services.payments.webhook_metrics import (
    PAYMENT_WEBHOOK_TOTAL,
    create_payment_webhook_series,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.billing import (
    PaymentCheckoutStarted,
    SubscriptionCancellationRequested,
)
from tests.conftest import FAKE_USER
from tests.helpers import series_labels
from tests.unit.services.conftest import SUBSCRIPTION_DATA_PAYLOAD, _make_webhook_event

BASE_URL = "/api/v1/payments"
ENDPOINTS = "app.api.v1.endpoints.payments"
PLANS_URL = f"{BASE_URL}/plans"
SUBSCRIPTIONS_URL = "/api/v1/payments/subscriptions"
CHECKOUT_SESSION_URL = "/api/v1/payments/checkout-session"
SUBSCRIPTIONS_CANCEL_URL = "/api/v1/payments/subscriptions/cancel"
VERIFY_PAYMENT_URL = "/api/v1/payments/verify-payment"
SUBSCRIPTION_STATUS_URL = "/api/v1/payments/subscription-status"
WEBHOOK_URL = "/api/v1/payments/webhooks/dodo"
DISCOUNT_CODES_URL = "/api/v1/payments/discount-codes"


_WEBHOOK_HEADERS = {
    "content-type": "application/json",
    "webhook-id": "wh_123",
    "webhook-timestamp": "1234567890",
    "webhook-signature": "v1,sig_abc",
}


def _webhook_count(outcome: str, seller: Seller = Seller.DODO) -> float:
    return (
        REGISTRY.get_sample_value(
            "gaia_payment_webhook_total", {"seller": seller, "outcome": outcome}
        )
        or 0.0
    )


def _make_plan(**overrides) -> dict:
    base = {
        "id": "plan_123",
        "dodo_product_id": "prod_abc",
        "name": "Pro Monthly",
        "plan_type": "pro",
        "description": "Pro plan billed monthly",
        "amount": 999,
        "currency": "USD",
        "duration": "monthly",
        "max_users": None,
        "features": ["feature_a", "feature_b"],
        "is_active": True,
        "created_at": "2025-01-01T00:00:00Z",
        "updated_at": "2025-01-01T00:00:00Z",
    }
    base.update(overrides)
    return base


def _make_subscription_status(**overrides) -> dict:
    base = {
        "user_id": "507f1f77bcf86cd799439011",
        "current_plan": None,
        "subscription": None,
        "latest_subscription": None,
        "is_subscribed": False,
        "days_remaining": None,
        "can_upgrade": True,
        "can_downgrade": True,
        "has_subscription": None,
        "plan_type": None,
        "status": None,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# GET /plans
# ---------------------------------------------------------------------------


class TestGetPlans:
    """Tests for the get plans endpoint."""

    async def test_get_plans_returns_200(self, client: AsyncClient):
        mock_plans = [_make_plan()]
        with patch(
            "app.services.payments.payment_service.payment_service.get_plans",
            new_callable=AsyncMock,
            return_value=mock_plans,
        ):
            response = await client.get(PLANS_URL)

        assert response.status_code == 200

    async def test_get_plans_active_only_default(self, client: AsyncClient):
        with patch(
            "app.services.payments.payment_service.payment_service.get_plans",
            new_callable=AsyncMock,
            return_value=[],
        ) as mock_get:
            await client.get(PLANS_URL)

        mock_get.assert_awaited_once_with(active_only=True)

    async def test_get_plans_active_only_false(self, client: AsyncClient):
        with patch(
            "app.services.payments.payment_service.payment_service.get_plans",
            new_callable=AsyncMock,
            return_value=[],
        ) as mock_get:
            await client.get(PLANS_URL, params={"active_only": "false"})

        mock_get.assert_awaited_once_with(active_only=False)

    async def test_get_plans_empty_list(self, client: AsyncClient):
        with patch(
            "app.services.payments.payment_service.payment_service.get_plans",
            new_callable=AsyncMock,
            return_value=[],
        ):
            response = await client.get(PLANS_URL)

        assert response.status_code == 200
        assert response.json() == []


class TestGetDiscountCodes:
    """The founder letter advertises whatever coupon the server is configured with."""

    async def test_returns_the_configured_founder_letter_code(self, client: AsyncClient):
        with patch("app.services.payments.discount_codes.settings") as settings:
            settings.FOUNDER_LETTER_DISCOUNT_CODE = "THANKYOU40"
            response = await client.get(DISCOUNT_CODES_URL)

        assert response.status_code == 200
        assert response.json() == {"founder_letter": "THANKYOU40"}

    async def test_wide_event_names_the_caller_and_the_operation(self, client: AsyncClient):
        with patch("app.api.v1.endpoints.payments.log") as mock_log:
            response = await client.get(DISCOUNT_CODES_URL)

        assert response.status_code == 200
        mock_log.set.assert_called_once_with(
            user={"id": "507f1f77bcf86cd799439011"},
            payment={"operation": "get_discount_codes"},
        )

    async def test_an_unset_code_is_null(self, client: AsyncClient):
        with patch("app.services.payments.discount_codes.settings") as settings:
            settings.FOUNDER_LETTER_DISCOUNT_CODE = None
            response = await client.get(DISCOUNT_CODES_URL)

        assert response.json() == {"founder_letter": None}

    async def test_requires_authentication(self, unauthed_client: AsyncClient):
        response = await unauthed_client.get(DISCOUNT_CODES_URL)

        assert response.status_code in (401, 403)


# ---------------------------------------------------------------------------
# POST /subscriptions
# ---------------------------------------------------------------------------


class TestCreateSubscription:
    """Tests for the create subscription endpoint."""

    async def test_create_subscription_returns_200(self, client: AsyncClient):
        mock_result = CreateSubscriptionResponse(
            subscription_id="sess_abc",
            payment_link="https://pay.example.com/link",
            status="payment_link_created",
        )
        with patch(
            "app.services.payments.payment_service.payment_service.create_subscription",
            new_callable=AsyncMock,
            return_value=mock_result,
        ):
            response = await client.post(
                SUBSCRIPTIONS_URL,
                json={"product_id": "prod_abc", "quantity": 1},
            )

        assert response.status_code == 200
        data = response.json()
        assert data == {
            "subscription_id": "sess_abc",
            "payment_link": "https://pay.example.com/link",
            "status": "payment_link_created",
        }

    @pytest.mark.regression
    async def test_create_subscription_default_quantity(self, client: AsyncClient):
        with patch(
            "app.services.payments.payment_service.payment_service.create_subscription",
            new_callable=AsyncMock,
            return_value=CreateSubscriptionResponse(
                subscription_id="sess_abc",
                payment_link="https://pay.example.com/link",
                status="payment_link_created",
            ),
        ) as mock_create:
            with patch("app.services.payments.charges.capture") as mock_capture:
                await client.post(
                    SUBSCRIPTIONS_URL,
                    json={"product_id": "prod_abc"},
                )

        mock_create.assert_awaited_once_with("507f1f77bcf86cd799439011", "prod_abc", 1, None)
        # A bundle deployed before `source` existed still checks out; the event
        # carries a null source rather than being silently mis-attributed.
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            PaymentCheckoutStarted(
                quantity=1, source=None, checkout_flow="redirect", plan_id="prod_abc"
            ),
        )

    @pytest.mark.regression
    @pytest.mark.parametrize("quantity", [0, 2, -1])
    async def test_create_subscription_refuses_any_quantity_but_one(
        self, client: AsyncClient, quantity: int
    ):
        with patch(
            "app.services.payments.payment_service.payment_service.create_subscription",
            new_callable=AsyncMock,
        ) as mock_create:
            response = await client.post(
                SUBSCRIPTIONS_URL, json={"product_id": "prod_abc", "quantity": quantity}
            )

        assert response.status_code == 422
        mock_create.assert_not_awaited()

    @pytest.mark.regression
    async def test_create_subscription_attributes_the_redirect_path_to_its_source(
        self, client: AsyncClient
    ):
        """The legacy redirect path emits the same event name as the overlay, so the funnel reads one event with a source/checkout_flow split."""
        with patch(
            "app.services.payments.payment_service.payment_service.create_subscription",
            new_callable=AsyncMock,
            return_value=CreateSubscriptionResponse(
                subscription_id="sess_abc",
                payment_link="https://pay.example.com/link",
                status="payment_link_created",
            ),
        ):
            with patch("app.services.payments.charges.capture") as mock_capture:
                response = await client.post(
                    SUBSCRIPTIONS_URL,
                    json={"product_id": "prod_abc", "source": "payment_retry"},
                )

        assert response.status_code == 200
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            PaymentCheckoutStarted(
                quantity=1, source="payment_retry", checkout_flow="redirect", plan_id="prod_abc"
            ),
        )

    async def test_create_subscription_rejects_an_unknown_source(self, client: AsyncClient):
        response = await client.post(
            SUBSCRIPTIONS_URL, json={"product_id": "prod_abc", "source": "billboard"}
        )
        assert response.status_code == 422

    async def test_create_subscription_forwards_discount_code(self, client: AsyncClient):
        """A code offered in the app (the founder's letter) reaches the checkout session."""
        with patch(
            "app.services.payments.payment_service.payment_service.create_subscription",
            new_callable=AsyncMock,
            return_value=CreateSubscriptionResponse(
                subscription_id="sess_abc",
                payment_link="https://pay.example.com/link",
                status="payment_link_created",
            ),
        ) as mock_create:
            await client.post(
                SUBSCRIPTIONS_URL,
                json={"product_id": "prod_abc", "discount_code": "THANKYOU40"},
            )

        mock_create.assert_awaited_once_with(
            "507f1f77bcf86cd799439011", "prod_abc", 1, "THANKYOU40"
        )

    async def test_create_subscription_missing_product_id_returns_422(self, client: AsyncClient):
        response = await client.post(SUBSCRIPTIONS_URL, json={})
        assert response.status_code == 422

    async def test_create_subscription_service_error_returns_500(self, client: AsyncClient):
        """Endpoint catches exceptions and returns 500."""
        with patch(
            "app.services.payments.payment_service.payment_service.create_subscription",
            new_callable=AsyncMock,
            side_effect=Exception("Payment gateway error"),
        ):
            response = await client.post(
                SUBSCRIPTIONS_URL,
                json={"product_id": "prod_abc"},
            )

        assert response.status_code == 500

    async def test_create_subscription_propagates_http_errors(self, client: AsyncClient):
        """The service's 409 ("Active subscription exists") used to reach the client as a 500 via the blanket handler re-wrapping it."""
        from fastapi import HTTPException

        with patch(
            "app.services.payments.payment_service.payment_service.create_subscription",
            new_callable=AsyncMock,
            side_effect=HTTPException(status_code=409, detail="Active subscription exists"),
        ):
            response = await client.post(SUBSCRIPTIONS_URL, json={"product_id": "prod_abc"})

        assert response.status_code == 409
        assert response.json()["message"] == "Active subscription exists"


# ---------------------------------------------------------------------------
# POST /checkout-session
# ---------------------------------------------------------------------------


class TestCreateCheckoutSession:
    """The overlay's session endpoint: authenticated, never paywalled (a non-subscriber calling it is the entire point)."""

    async def test_returns_the_checkout_url_for_the_requested_cycle(self, client: AsyncClient):
        checkout = CreateSubscriptionResponse(
            subscription_id="sess_overlay",
            payment_link="https://checkout.dodopayments.com/sess_overlay",
            status="payment_link_created",
        )
        with patch(
            "app.services.payments.payment_service.payment_service.create_pro_checkout",
            new_callable=AsyncMock,
            return_value=ProCheckout(plan=PlanResponse(**_make_plan()), checkout=checkout),
        ) as mock_create:
            response = await client.post(
                CHECKOUT_SESSION_URL,
                json={"billing_cycle": "yearly", "source": "pricing_card"},
            )

        assert response.status_code == 200
        assert response.json() == {
            "subscription_id": "sess_overlay",
            "payment_link": "https://checkout.dodopayments.com/sess_overlay",
            "status": "payment_link_created",
        }
        mock_create.assert_awaited_once_with(
            "507f1f77bcf86cd799439011", PlanDuration.YEARLY, CheckoutSource.PRICING_CARD
        )

    @pytest.mark.regression
    async def test_attributes_the_overlay_checkout_to_its_source(self, client: AsyncClient):
        """The server is the single emitter of payment:checkout_started, so the funnel's attribution has to arrive on this call."""
        with patch(
            "app.services.payments.payment_service.payment_service.create_pro_checkout",
            new_callable=AsyncMock,
            return_value=ProCheckout(
                plan=PlanResponse(**_make_plan()),
                checkout=CreateSubscriptionResponse(
                    subscription_id="sess_overlay",
                    payment_link="https://checkout.dodopayments.com/sess_overlay",
                    status="payment_link_created",
                ),
            ),
        ):
            with patch("app.services.payments.charges.capture") as mock_capture:
                await client.post(
                    CHECKOUT_SESSION_URL,
                    json={"billing_cycle": "monthly", "source": "paywall_modal"},
                )

        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            PaymentCheckoutStarted(
                billing_cycle=PlanDuration.MONTHLY,
                source="paywall_modal",
                checkout_flow="overlay",
                plan_id="prod_abc",
            ),
        )

    async def test_rejects_a_checkout_with_no_source(self, client: AsyncClient):
        """Attribution is not optional on the path that replaced the client emitter — an unattributed checkout would silently vanish from the funnel."""
        response = await client.post(CHECKOUT_SESSION_URL, json={"billing_cycle": "monthly"})
        assert response.status_code == 422

    async def test_rejects_an_unknown_source(self, client: AsyncClient):
        response = await client.post(
            CHECKOUT_SESSION_URL, json={"billing_cycle": "monthly", "source": "billboard"}
        )
        assert response.status_code == 422

    async def test_defaults_to_the_monthly_cycle(self, client: AsyncClient):
        with patch(
            "app.services.payments.payment_service.payment_service.create_pro_checkout",
            new_callable=AsyncMock,
            return_value=ProCheckout(
                plan=PlanResponse(**_make_plan()),
                checkout=CreateSubscriptionResponse(
                    subscription_id="sess_overlay",
                    payment_link="https://checkout.dodopayments.com/sess_overlay",
                    status="payment_link_created",
                ),
            ),
        ) as mock_create:
            await client.post(CHECKOUT_SESSION_URL, json={"source": "checkout_resume"})

        mock_create.assert_awaited_once_with(
            "507f1f77bcf86cd799439011", PlanDuration.MONTHLY, CheckoutSource.CHECKOUT_RESUME
        )

    async def test_rejects_an_unknown_billing_cycle(self, client: AsyncClient):
        response = await client.post(
            CHECKOUT_SESSION_URL, json={"billing_cycle": "weekly", "source": "pricing_card"}
        )
        assert response.status_code == 422

    async def test_requires_authentication(self, unauthed_client: AsyncClient):
        response = await unauthed_client.post(CHECKOUT_SESSION_URL, json={"source": "pricing_card"})
        assert response.status_code in (401, 403)

    async def test_wide_event_carries_the_checkout_request_before_dodo_is_called(
        self, client: AsyncClient
    ):
        """The request context is stamped up front, so a checkout that fails inside Dodo still shows who asked for which cycle from where."""
        with (
            patch("app.api.v1.endpoints.payments.log") as mock_log,
            patch(
                "app.services.payments.payment_service.payment_service.create_pro_checkout",
                new_callable=AsyncMock,
                return_value=ProCheckout(
                    plan=PlanResponse(**_make_plan()),
                    checkout=CreateSubscriptionResponse(
                        subscription_id="sess_overlay",
                        payment_link="https://checkout.dodopayments.com/sess_overlay",
                        status="payment_link_created",
                    ),
                ),
            ),
        ):
            response = await client.post(
                CHECKOUT_SESSION_URL,
                json={"billing_cycle": "yearly", "source": "pricing_card"},
            )

        assert response.status_code == 200
        mock_log.set.assert_called_once_with(
            user={"id": "507f1f77bcf86cd799439011"},
            payment={
                "operation": "create_checkout_session",
                "billing_cycle": PlanDuration.YEARLY,
                "source": CheckoutSource.PRICING_CARD,
            },
        )

    async def test_audits_the_minted_session_against_the_plan_it_was_priced_from(
        self, client: AsyncClient
    ):
        """Money moves here: the audit trail must name the caller, the Dodo product charged, and the session id support can look up."""
        with (
            patch("app.api.v1.endpoints.payments.log") as mock_log,
            patch(
                "app.services.payments.payment_service.payment_service.create_pro_checkout",
                new_callable=AsyncMock,
                return_value=ProCheckout(
                    plan=PlanResponse(**_make_plan(dodo_product_id="prod_yearly")),
                    checkout=CreateSubscriptionResponse(
                        subscription_id="sess_overlay",
                        payment_link="https://checkout.dodopayments.com/sess_overlay",
                        status="payment_link_created",
                    ),
                ),
            ),
        ):
            response = await client.post(
                CHECKOUT_SESSION_URL,
                json={"billing_cycle": "monthly", "source": "paywall_modal"},
            )

        assert response.status_code == 200
        mock_log.set_ns.assert_called_once_with("payment", session_id="sess_overlay")
        mock_log.audit.assert_called_once_with(
            "overlay checkout session created",
            actor="507f1f77bcf86cd799439011",
            resource="prod_yearly",
            provider="dodo",
        )


# ---------------------------------------------------------------------------
# POST /subscriptions/cancel
# ---------------------------------------------------------------------------


class TestCancelSubscription:
    """Tests for the cancel subscription endpoint."""

    async def test_cancel_subscription_returns_updated_status(self, client: AsyncClient):
        fields: dict[str, Any] = {
            **_make_subscription_status(),
            "is_subscribed": True,
            "subscription": SubscriptionDocument(
                dodo_subscription_id="sub_xyz789",
                user_id="507f1f77bcf86cd799439011",
                status=SubscriptionStatus.ACTIVE,
                cancel_at_next_billing_date=True,
            ),
        }
        mock_status = UserSubscriptionStatus.model_validate(fields)
        with (
            patch(
                "app.services.payments.payment_service.payment_service.cancel_subscription",
                new_callable=AsyncMock,
                return_value=mock_status,
            ) as mock_cancel,
            patch("app.api.v1.endpoints.payments.capture") as mock_capture,
            patch("app.api.v1.endpoints.payments.log") as mock_log,
        ):
            response = await client.post(SUBSCRIPTIONS_CANCEL_URL)

        assert response.status_code == 200
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id), SubscriptionCancellationRequested()
        )
        mock_cancel.assert_awaited_once_with("507f1f77bcf86cd799439011")
        mock_log.set.assert_any_call(payment={"subscription_id": "sub_xyz789", "status": "active"})

    async def test_cancel_subscription_service_error_returns_500(self, client: AsyncClient):
        with patch(
            "app.services.payments.payment_service.payment_service.cancel_subscription",
            new_callable=AsyncMock,
            side_effect=Exception("Payment gateway error"),
        ):
            response = await client.post(SUBSCRIPTIONS_CANCEL_URL)

        assert response.status_code == 500

    async def test_cancel_subscription_propagates_http_errors(self, client: AsyncClient):
        """Service HTTPExceptions (404 no subscription) pass through unchanged."""
        from fastapi import HTTPException

        with patch(
            "app.services.payments.payment_service.payment_service.cancel_subscription",
            new_callable=AsyncMock,
            side_effect=HTTPException(status_code=404, detail="No active subscription to cancel"),
        ):
            response = await client.post(SUBSCRIPTIONS_CANCEL_URL)

        assert response.status_code == 404
        assert "No active subscription" in response.json()["message"]


# ---------------------------------------------------------------------------
# POST /verify-payment
# ---------------------------------------------------------------------------


class TestVerifyPayment:
    """Tests for the verify payment endpoint."""

    async def test_verify_payment_completed(self, client: AsyncClient):
        with patch(
            "app.services.payments.payment_service.payment_service.verify_payment_completion",
            new_callable=AsyncMock,
            return_value=PaymentVerificationResponse(
                payment_completed=True,
                subscription_id="sub_123",
                message="Payment verified",
            ),
        ):
            response = await client.post(VERIFY_PAYMENT_URL)

        assert response.status_code == 200
        data = response.json()
        assert data["payment_completed"] is True
        assert data["subscription_id"] == "sub_123"

    async def test_verify_payment_not_completed(self, client: AsyncClient):
        with patch(
            "app.services.payments.payment_service.payment_service.verify_payment_completion",
            new_callable=AsyncMock,
            return_value=PaymentVerificationResponse(
                payment_completed=False,
                subscription_id=None,
                message="No payment found",
            ),
        ):
            response = await client.post(VERIFY_PAYMENT_URL)

        assert response.status_code == 200
        data = response.json()
        assert data["payment_completed"] is False

    async def test_verify_payment_hands_the_returned_subscription_to_its_own_user(
        self, client: AsyncClient
    ):
        """The id off Dodo's return URL is forwarded for reconciliation scoped to the authenticated caller, never to whoever the id belongs to."""
        with patch(
            "app.services.payments.payment_service.payment_service.verify_payment_completion",
            new_callable=AsyncMock,
            return_value=PaymentVerificationResponse(
                payment_completed=True,
                subscription_id="sub_returned",
                message="Payment verified",
            ),
        ) as mock_verify:
            response = await client.post(
                VERIFY_PAYMENT_URL, json={"subscription_id": "sub_returned"}
            )

        assert response.status_code == 200
        mock_verify.assert_awaited_once_with(
            "507f1f77bcf86cd799439011", subscription_id="sub_returned"
        )

    async def test_verify_payment_without_a_body_reconciles_nothing(self, client: AsyncClient):
        """A poll with no returned id is the plain webhook-landed check — the service is still told there is nothing to reconcile against."""
        with patch(
            "app.services.payments.payment_service.payment_service.verify_payment_completion",
            new_callable=AsyncMock,
            return_value=PaymentVerificationResponse(
                payment_completed=False,
                subscription_id=None,
                message="No payment found",
            ),
        ) as mock_verify:
            response = await client.post(VERIFY_PAYMENT_URL)

        assert response.status_code == 200
        mock_verify.assert_awaited_once_with("507f1f77bcf86cd799439011", subscription_id=None)

    async def test_verify_payment_service_error_returns_500(self, client: AsyncClient):
        """Endpoint catches exceptions and returns 500."""
        with patch(
            "app.services.payments.payment_service.payment_service.verify_payment_completion",
            new_callable=AsyncMock,
            side_effect=Exception("DB unavailable"),
        ):
            response = await client.post(VERIFY_PAYMENT_URL)

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /subscription-status
# ---------------------------------------------------------------------------


class TestGetSubscriptionStatus:
    """Tests for the get subscription status endpoint."""

    async def test_get_subscription_status_free_user(self, client: AsyncClient):
        mock_status = UserSubscriptionStatus.model_validate(_make_subscription_status())
        with patch(
            "app.services.payments.payment_service.payment_service.get_user_subscription_status",
            new_callable=AsyncMock,
            return_value=mock_status,
        ):
            response = await client.get(SUBSCRIPTION_STATUS_URL)

        assert response.status_code == 200

    async def test_get_subscription_status_subscribed_user(self, client: AsyncClient):
        mock_status = UserSubscriptionStatus.model_validate(
            _make_subscription_status(is_subscribed=True, days_remaining=25)
        )
        with patch(
            "app.services.payments.payment_service.payment_service.get_user_subscription_status",
            new_callable=AsyncMock,
            return_value=mock_status,
        ):
            response = await client.get(SUBSCRIPTION_STATUS_URL)

        assert response.status_code == 200

    async def test_get_subscription_status_service_error_returns_500(self, client: AsyncClient):
        """Exception is caught by endpoint try/except and returns 500."""
        with patch(
            "app.services.payments.payment_service.payment_service.get_user_subscription_status",
            new_callable=AsyncMock,
            side_effect=Exception("Redis unavailable"),
        ):
            resp = await client.get(SUBSCRIPTION_STATUS_URL)

        assert resp.status_code == 500


# ---------------------------------------------------------------------------
# POST /webhooks/dodo
# ---------------------------------------------------------------------------


class TestDodoWebhook:
    """Tests for the Dodo webhook endpoint."""

    async def test_webhook_valid_signature_returns_200(self, client: AsyncClient):
        mock_result = MagicMock(
            event_type="subscription.created",
            status="processed",
            message="ok",
        )
        with (
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
                return_value=True,
            ),
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.process_webhook",
                new_callable=AsyncMock,
                return_value=mock_result,
            ),
            patch("app.api.v1.endpoints.payments.log") as mock_log,
        ):
            response = await client.post(
                WEBHOOK_URL,
                content='{"type": "subscription.created", "data": {}}',
                headers={
                    "content-type": "application/json",
                    "webhook-id": "wh_123",
                    "webhook-timestamp": "1234567890",
                    "webhook-signature": "v1,sig_abc",
                },
            )

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "success"
        assert data["event_type"] == "subscription.created"
        mock_log.set_ns.assert_any_call("payment", event_type="subscription.created")

    async def test_a_failed_result_asks_dodo_to_retry_instead_of_acknowledging(
        self, client: AsyncClient
    ):
        """A 200 tells Dodo the delivery landed and it never resends, so a handler that could not complete must not return one — the event is lost for good."""
        mock_result = MagicMock(
            event_type="subscription.active",
            status="failed",
            message="User not found",
        )
        with (
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
                return_value=True,
            ),
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.process_webhook",
                new_callable=AsyncMock,
                return_value=mock_result,
            ),
        ):
            response = await client.post(
                WEBHOOK_URL,
                content='{"type": "subscription.active", "data": {}}',
                headers={
                    "content-type": "application/json",
                    "webhook-id": "wh_123",
                    "webhook-timestamp": "1234567890",
                    "webhook-signature": "v1,sig_abc",
                },
            )

        assert response.status_code == 503
        assert "User not found" in response.json()["message"]

    async def test_a_refused_delivery_is_not_narrated_as_processed(self, client: AsyncClient):
        """It used to log "Webhook processed" at info on the way to refusing the delivery, so a failure read as a success on every dashboard."""
        mock_result = MagicMock(
            event_type="subscription.active",
            status="failed",
            message="User not found",
        )
        with (
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
                return_value=True,
            ),
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.process_webhook",
                new_callable=AsyncMock,
                return_value=mock_result,
            ),
            patch("app.api.v1.endpoints.payments.log") as mock_log,
        ):
            await client.post(
                WEBHOOK_URL,
                content='{"type": "subscription.active", "data": {}}',
                headers={
                    "content-type": "application/json",
                    "webhook-id": "wh_123",
                    "webhook-timestamp": "1234567890",
                    "webhook-signature": "v1,sig_abc",
                },
            )

        # This entry is the only record a delivery was refused. Four mutants
        # survived under an assertion that only read args[0].
        mock_log.error.assert_called_once_with(
            f"{LogTag.PAYMENT} Webhook not acknowledged; asking the seller to redeliver",
            event_type="subscription.active",
            processing_status="failed",
            failure_reason="User not found",
        )
        assert not any(
            "Webhook processed" in str(call.args[0]) for call in mock_log.info.call_args_list
        )

    async def test_an_ownerless_activation_is_abandoned_and_its_claim_released(
        self, client: AsyncClient
    ):
        """A subscription.active whose owner GAIA cannot resolve is acknowledged but left re-drivable by hand — claim released — once the cause is fixed."""
        # No user id in the metadata, so ownership falls to the customer email.
        ownerless = {**SUBSCRIPTION_DATA_PAYLOAD, "metadata": {}}
        payload = json.dumps(_make_webhook_event("subscription.active", ownerless))

        with (
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
                return_value=True,
            ),
            patch("app.services.payments.webhook_delivery.processed_webhook_repository") as claims,
            patch("app.services.payments.subscription_events.subscription_repository") as subs,
            patch("app.services.payments.subscription_events.user_repository") as users,
            patch("app.services.payments.subscription_events.plan_repository") as plans,
        ):
            plans.get_pro_by_product_id = AsyncMock(return_value=MagicMock())
            claims.claim = AsyncMock(return_value=True)
            claims.record_outcome = AsyncMock()
            subs.get_by_seller_id = AsyncMock(return_value=None)
            subs.create = AsyncMock()
            # ...and that email belongs to no GAIA account.
            users.get_by_email = AsyncMock(return_value=None)

            response = await client.post(
                WEBHOOK_URL,
                content=payload,
                headers={
                    "content-type": "application/json",
                    "webhook-id": "wh_ownerless",
                    "webhook-timestamp": "1234567890",
                    "webhook-signature": "v1,sig_abc",
                },
            )

        assert response.status_code == 200
        assert response.json()["processing_status"] == "abandoned"
        claims.record_outcome.assert_not_awaited()
        subs.create.assert_not_awaited()

    @pytest.mark.regression
    async def test_a_renewal_that_beats_its_activation_is_sent_back_without_an_error(
        self, client: AsyncClient
    ):
        """Sentry GAIA-BACKEND-44T/44V: Dodo delivers subscription.renewed just before subscription.active at checkout."""
        early = _make_webhook_event("subscription.renewed", SUBSCRIPTION_DATA_PAYLOAD)
        early["timestamp"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        payload = json.dumps(early)

        with (
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
                return_value=True,
            ),
            patch("app.services.payments.webhook_delivery.processed_webhook_repository") as claims,
            patch("app.services.payments.subscription_events.subscription_repository") as subs,
            patch("app.api.v1.endpoints.payments.log") as mock_log,
        ):
            claims.claim = AsyncMock(return_value=True)
            claims.record_outcome = AsyncMock()
            subs.get_by_seller_id = AsyncMock(return_value=None)

            response = await client.post(
                WEBHOOK_URL,
                content=payload,
                headers={
                    "content-type": "application/json",
                    "webhook-id": "wh_renew_early",
                    "webhook-timestamp": "1234567890",
                    "webhook-signature": "v1,sig_abc",
                },
            )

        assert response.status_code == 409
        assert response.json()["message"] == "Subscription not activated yet"
        claims.record_outcome.assert_not_awaited()
        mock_log.error.assert_not_called()
        mock_log.warning.assert_called_once_with(
            f"{LogTag.PAYMENT} Webhook deferred; asking the seller to redeliver once the activation lands",
            event_type="subscription.renewed",
            processing_status="deferred",
            failure_reason="Subscription not activated yet",
        )

    async def test_an_abandoned_delivery_is_acknowledged_and_logged_as_an_error(
        self, client: AsyncClient
    ):
        """A permanent failure (no GAIA user, or a lifecycle event for a row that never arrived) is acknowledged, not 503'd, with the failure at error level."""
        mock_result = MagicMock(
            event_type="subscription.active",
            status="abandoned",
            message="User not found",
        )
        with (
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
                return_value=True,
            ),
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.process_webhook",
                new_callable=AsyncMock,
                return_value=mock_result,
            ),
            patch("app.api.v1.endpoints.payments.log") as mock_log,
        ):
            response = await client.post(
                WEBHOOK_URL,
                content='{"type": "subscription.active", "data": {}}',
                headers={
                    "content-type": "application/json",
                    "webhook-id": "wh_123",
                    "webhook-timestamp": "1234567890",
                    "webhook-signature": "v1,sig_abc",
                },
            )

        assert response.status_code == 200
        assert response.json()["processing_status"] == "abandoned"
        mock_log.error.assert_called_once_with(
            f"{LogTag.PAYMENT} Webhook abandoned; the delivery cannot be completed by a retry",
            event_type="subscription.active",
            processing_status="abandoned",
            failure_reason="User not found",
        )
        assert not any(
            "Webhook processed" in str(call.args[0]) for call in mock_log.info.call_args_list
        )

    @pytest.mark.parametrize(
        ("status", "code"),
        [("processed", 200), ("failed", 503), ("deferred", 409), ("abandoned", 200)],
    )
    async def test_a_delivery_counts_under_the_status_it_was_processed_to(
        self, client: AsyncClient, status: str, code: int
    ):
        before = _webhook_count(status)
        result = MagicMock(event_type="subscription.active", status=status, message="m")
        with (
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
                return_value=True,
            ),
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.process_webhook",
                new_callable=AsyncMock,
                return_value=result,
            ),
        ):
            response = await client.post(WEBHOOK_URL, content="{}", headers=_WEBHOOK_HEADERS)

        assert response.status_code == code
        assert _webhook_count(status) == before + 1

    async def test_an_unsigned_delivery_counts_invalid_signature(self, client: AsyncClient):
        before = _webhook_count("invalid_signature")
        with patch(
            "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
            return_value=False,
        ):
            response = await client.post(WEBHOOK_URL, content="{}", headers=_WEBHOOK_HEADERS)

        assert response.status_code == 401
        assert _webhook_count("invalid_signature") == before + 1

    async def test_a_handler_that_raises_counts_error(self, client: AsyncClient):
        before = _webhook_count("error")
        with (
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
                return_value=True,
            ),
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.process_webhook",
                new_callable=AsyncMock,
                side_effect=RuntimeError("db down"),
            ),
        ):
            response = await client.post(WEBHOOK_URL, content="{}", headers=_WEBHOOK_HEADERS)

        assert response.status_code == 500
        assert _webhook_count("error") == before + 1

    async def test_webhook_invalid_signature_returns_401(self, client: AsyncClient):
        with patch(
            "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
            return_value=False,
        ):
            response = await client.post(
                WEBHOOK_URL,
                content='{"type": "subscription.created"}',
                headers={
                    "content-type": "application/json",
                    "webhook-id": "wh_123",
                    "webhook-timestamp": "1234567890",
                    "webhook-signature": "v1,bad_sig",
                },
            )

        assert response.status_code == 401
        assert "Invalid webhook signature" in response.json()["message"]

    async def test_webhook_missing_headers_returns_422(self, client: AsyncClient):
        response = await client.post(
            WEBHOOK_URL,
            content='{"type": "test"}',
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 422

    async def test_webhook_invalid_json_returns_400(self, client: AsyncClient):
        before = _webhook_count("error")
        with patch(
            "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
            return_value=True,
        ):
            response = await client.post(
                WEBHOOK_URL,
                content="not-valid-json",
                headers={
                    "content-type": "application/json",
                    "webhook-id": "wh_123",
                    "webhook-timestamp": "1234567890",
                    "webhook-signature": "v1,sig_abc",
                },
            )

        assert response.status_code == 400
        assert "Invalid JSON" in response.json()["message"]
        assert _webhook_count("error") == before + 1

    def test_every_webhook_series_exists_before_the_first_delivery(self):
        PAYMENT_WEBHOOK_TOTAL.clear()

        create_payment_webhook_series()

        assert series_labels("gaia_payment_webhook_total") == {
            (seller, outcome)
            for seller in ("dodo", "apple")
            for outcome in (
                "processed",
                "ignored",
                "failed",
                "deferred",
                "abandoned",
                "invalid_signature",
                "error",
            )
        }

    async def test_webhook_processing_error_returns_500(self, client: AsyncClient):
        with (
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.verify_webhook_signature",
                return_value=True,
            ),
            patch(
                "app.services.payments.payment_webhook_service.payment_webhook_service.process_webhook",
                new_callable=AsyncMock,
                side_effect=RuntimeError("processing failed"),
            ),
        ):
            response = await client.post(
                WEBHOOK_URL,
                content='{"type": "subscription.created"}',
                headers={
                    "content-type": "application/json",
                    "webhook-id": "wh_123",
                    "webhook-timestamp": "1234567890",
                    "webhook-signature": "v1,sig_abc",
                },
            )

        assert response.status_code == 500
        assert "Webhook processing failed" in response.json()["message"]


CUSTOMER_PORTAL_URL = "/api/v1/payments/customer-portal"
PAYMENT_HISTORY_URL = "/api/v1/payments/payment-history"
SERVICE = "app.services.payments.payment_service.payment_service"


class TestCustomerPortalEndpoint:
    async def test_opens_the_portal_for_the_caller(self, client: AsyncClient):
        with (
            patch(
                f"{SERVICE}.get_customer_portal_url",
                new_callable=AsyncMock,
                return_value=CustomerPortalLink(url="https://portal.dodo.test/sess"),
            ) as minted,
            patch("app.api.v1.endpoints.payments.log") as route_log,
        ):
            response = await client.post(CUSTOMER_PORTAL_URL)

        assert response.status_code == 200
        assert response.json() == {"url": "https://portal.dodo.test/sess"}
        minted.assert_awaited_once_with(FAKE_USER.user_id)
        assert route_log.set.call_args.kwargs == {
            "user": {"id": FAKE_USER.user_id},
            "payment": {"operation": "customer_portal"},
        }

    async def test_a_service_404_passes_through(self, client: AsyncClient):
        with patch(
            f"{SERVICE}.get_customer_portal_url",
            new_callable=AsyncMock,
            side_effect=HTTPException(404, "No subscription found"),
        ):
            response = await client.post(CUSTOMER_PORTAL_URL)

        assert response.status_code == 404
        assert response.json()["message"] == "No subscription found"

    async def test_an_unexpected_failure_is_a_500(self, client: AsyncClient):
        with patch(
            f"{SERVICE}.get_customer_portal_url",
            new_callable=AsyncMock,
            side_effect=RuntimeError("dodo down"),
        ):
            response = await client.post(CUSTOMER_PORTAL_URL)

        assert response.status_code == 500
        assert response.json()["message"] == "Failed to open billing portal"


class TestPaymentHistoryEndpoint:
    async def test_returns_the_callers_charges_at_the_limit(self, client: AsyncClient):
        entry = PaymentHistoryEntry(
            payment_id="pay_1",
            status="succeeded",
            amount=3000,
            currency="USD",
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            payment_method="card",
        )
        with (
            patch(
                f"{SERVICE}.get_payment_history", new_callable=AsyncMock, return_value=[entry]
            ) as history,
            patch("app.api.v1.endpoints.payments.log") as route_log,
        ):
            response = await client.get(PAYMENT_HISTORY_URL, params={"limit": 2})

        assert response.status_code == 200
        assert response.json() == [
            {
                "payment_id": "pay_1",
                "status": "succeeded",
                "amount": 3000,
                "currency": "USD",
                "created_at": "2026-01-01T00:00:00Z",
                "payment_method": "card",
            }
        ]
        history.assert_awaited_once_with(FAKE_USER.user_id, limit=2)
        assert route_log.set.call_args.kwargs == {
            "user": {"id": FAKE_USER.user_id},
            "payment": {"operation": "payment_history"},
        }

    async def test_a_service_error_passes_through(self, client: AsyncClient):
        with patch(
            f"{SERVICE}.get_payment_history",
            new_callable=AsyncMock,
            side_effect=HTTPException(502, "Payment service error: dodo down"),
        ):
            response = await client.get(PAYMENT_HISTORY_URL)

        assert response.status_code == 502
        assert response.json()["message"] == "Payment service error: dodo down"

    async def test_an_unexpected_failure_is_a_500(self, client: AsyncClient):
        with patch(
            f"{SERVICE}.get_payment_history",
            new_callable=AsyncMock,
            side_effect=RuntimeError("dodo down"),
        ):
            response = await client.get(PAYMENT_HISTORY_URL)

        assert response.status_code == 500
        assert response.json()["message"] == "Failed to read payment history"


class TestInvoiceDownloadEndpoint:
    async def test_returns_the_pdf_as_an_attachment(self, client: AsyncClient):
        with (
            patch(
                f"{SERVICE}.get_invoice_pdf_bytes",
                new_callable=AsyncMock,
                return_value=b"%PDF-1.4 fake",
            ) as download,
            patch("app.api.v1.endpoints.payments.log") as route_log,
        ):
            response = await client.get("/api/v1/payments/invoices/pay_1")

        assert response.status_code == 200
        assert response.content == b"%PDF-1.4 fake"
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["content-disposition"] == 'attachment; filename="invoice-pay_1.pdf"'
        download.assert_awaited_once_with(FAKE_USER.user_id, "pay_1")
        assert route_log.set.call_args.kwargs == {
            "user": {"id": FAKE_USER.user_id},
            "payment": {"operation": "invoice_download", "payment_id": "pay_1"},
        }

    async def test_a_service_404_passes_through(self, client: AsyncClient):
        with patch(
            f"{SERVICE}.get_invoice_pdf_bytes",
            new_callable=AsyncMock,
            side_effect=HTTPException(404, "Invoice not found"),
        ):
            response = await client.get("/api/v1/payments/invoices/pay_other")

        assert response.status_code == 404
        assert response.json()["message"] == "Invoice not found"

    async def test_an_unexpected_failure_is_a_500(self, client: AsyncClient):
        with patch(
            f"{SERVICE}.get_invoice_pdf_bytes",
            new_callable=AsyncMock,
            side_effect=RuntimeError("dodo down"),
        ):
            response = await client.get("/api/v1/payments/invoices/pay_1")

        assert response.status_code == 500
        assert response.json()["message"] == "Failed to download invoice"


class TestApplePurchases:
    async def test_starting_one_hands_the_phone_its_product_and_token_and_counts_a_checkout(
        self, client: AsyncClient
    ):
        prepared = PreparedApplePurchase(product_id="pro.monthly", account_token=UUID(int=1))
        with (
            patch(f"{ENDPOINTS}.prepare_purchase", AsyncMock(return_value=prepared)) as prepare,
            patch("app.services.payments.charges.capture") as mock_capture,
            patch(f"{ENDPOINTS}.log") as route_log,
        ):
            response = await client.post(
                f"{BASE_URL}/apple/prepare",
                json={"billing_cycle": "monthly", "source": "mobile_settings"},
            )

        assert response.status_code == 200
        assert response.json() == {"product_id": "pro.monthly", "account_token": str(UUID(int=1))}
        assert route_log.set.call_args.kwargs == {
            "user": {"id": FAKE_USER.user_id},
            "payment": {
                "operation": "prepare_apple_purchase",
                "billing_cycle": PlanDuration.MONTHLY,
                "source": "mobile_settings",
            },
        }
        _, event = mock_capture.call_args.args
        prepare.assert_awaited_once_with(FAKE_USER.user_id, PlanDuration.MONTHLY)
        assert event == PaymentCheckoutStarted(
            checkout_flow="app_store",
            plan_id="pro.monthly",
            source="mobile_settings",
            billing_cycle="monthly",
        )

    @pytest.mark.parametrize(
        ("raised", "status", "message"),
        [
            (AppleSignatureError("forged"), 400, "Apple did not sign this purchase"),
            (AppleVerificationUnavailable("down"), 503, "Apple could not be reached"),
            (ApplePayloadUnreadable("no price"), 400, "This purchase could not be read"),
        ],
    )
    async def test_a_purchase_apple_did_not_sign_or_cannot_be_checked_is_refused(
        self, client: AsyncClient, raised: Exception, status: int, message: str
    ):
        with patch(f"{ENDPOINTS}.record_purchase", AsyncMock(side_effect=raised)):
            response = await client.post(
                f"{BASE_URL}/apple/transactions", json={"signed_transaction": "jws"}
            )
        assert response.status_code == status
        assert response.json()["message"] == message

    async def test_a_recorded_purchase_answers_whose_it_is(self, client: AsyncClient):
        recorded = ApplePurchaseResponse(
            outcome=ApplePurchaseOutcome.BELONGS_TO_OTHER_ACCOUNT, other_account="al***@example.com"
        )
        with (
            patch(f"{ENDPOINTS}.record_purchase", AsyncMock(return_value=recorded)) as record,
            patch(f"{ENDPOINTS}.log") as route_log,
        ):
            response = await client.post(
                f"{BASE_URL}/apple/transactions", json={"signed_transaction": "jws"}
            )
        record.assert_awaited_once_with(FAKE_USER.user_id, "jws")
        assert route_log.set.call_args.kwargs == {
            "user": {"id": FAKE_USER.user_id},
            "payment": {"operation": "record_apple_purchase"},
        }
        assert response.json() == {
            "outcome": "belongs_to_other_account",
            "other_account": "al***@example.com",
        }

    @pytest.mark.parametrize(
        ("outcome", "status"),
        [
            (AppleSignatureError("forged"), 401),
            (AppleVerificationUnavailable("down"), 503),
            (ApplePayloadUnreadable("no uuid"), 400),
            (WebhookProcessingStatus.PROCESSED, 200),
            (WebhookProcessingStatus.IGNORED, 200),
            (WebhookProcessingStatus.ABANDONED, 200),
            (WebhookProcessingStatus.DEFERRED, 409),
            (WebhookProcessingStatus.FAILED, 503),
        ],
    )
    async def test_apple_is_asked_again_only_for_what_a_retry_can_land(
        self,
        unauthed_client: AsyncClient,
        outcome: Exception | WebhookProcessingStatus,
        status: int,
    ):
        process = (
            AsyncMock(side_effect=outcome)
            if isinstance(outcome, Exception)
            else AsyncMock(
                return_value=PaymentDeliveryResult(
                    event_type="DID_RENEW", status=outcome, message="m"
                )
            )
        )
        counted_as = {
            AppleSignatureError: "invalid_signature",
            AppleVerificationUnavailable: None,
            ApplePayloadUnreadable: "error",
        }.get(type(outcome), outcome)
        before = _webhook_count(str(counted_as), Seller.APPLE)
        with patch(f"{ENDPOINTS}.process_notification", process):
            response = await unauthed_client.post(
                f"{BASE_URL}/webhooks/apple", json={"signedPayload": "jws"}
            )

        assert response.status_code == status
        process.assert_awaited_once_with("jws")
        counted = _webhook_count(str(counted_as), Seller.APPLE) - before
        assert counted == (0 if counted_as is None else 1)

    @pytest.mark.parametrize(
        ("raised", "message"),
        [
            (AppleSignatureError("forged"), "Invalid webhook signature"),
            (AppleVerificationUnavailable("down"), "Could not verify the signature"),
            (ApplePayloadUnreadable("no uuid"), "Unreadable notification"),
        ],
    )
    async def test_a_refused_notification_says_why(
        self, unauthed_client: AsyncClient, raised: Exception, message: str
    ):
        with patch(f"{ENDPOINTS}.process_notification", AsyncMock(side_effect=raised)):
            response = await unauthed_client.post(
                f"{BASE_URL}/webhooks/apple", json={"signedPayload": "jws"}
            )
        assert response.json()["message"] == message


class TestAppleSwitchedOff:
    """No App Store app id is set in production: the state this ships in."""

    @pytest.mark.parametrize(
        ("path", "body"),
        [
            ("apple/prepare", {"billing_cycle": "monthly", "source": "mobile_settings"}),
            ("apple/transactions", {"signed_transaction": "jws"}),
            ("webhooks/apple", {"signedPayload": "jws"}),
        ],
    )
    async def test_every_apple_route_answers_as_if_it_did_not_exist(
        self, client: AsyncClient, path: str, body: dict[str, str]
    ):
        profile = baseline_profile(DeploymentKind.PRODUCTION)
        with (
            patch.object(type(settings), "deployment", profile),
            patch.object(settings, "APPLE_APP_ID", None),
        ):
            response = await client.post(f"{BASE_URL}/{path}", json=body)

        assert response.status_code == 404
        assert response.json()["message"] == "Pro is not sold in the app here"
