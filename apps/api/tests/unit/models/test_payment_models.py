"""Unit tests for the payment request models and the checkout-source enum."""

from pydantic import ValidationError
import pytest

from app.models.payment_models import (
    CheckoutSource,
    CreateCheckoutSessionRequest,
    CreateSubscriptionRequest,
    PlanDuration,
    SubscriptionDocument,
    VerifyPaymentRequest,
)
from tests.helpers import unchecked

# ---------------------------------------------------------------------------
# CheckoutSource.return_path
# ---------------------------------------------------------------------------


class TestCheckoutSourceReturnPath:
    def test_every_source_maps_to_its_return_path(self) -> None:
        """Only a checkout started in the wizard returns to the wizard."""
        assert {source: source.return_path for source in CheckoutSource} == {
            CheckoutSource.PAYWALL_MODAL: "/payment/success",
            CheckoutSource.PRICING_CARD: "/payment/success",
            CheckoutSource.PAYMENT_RETRY: "/payment/success",
            CheckoutSource.CHECKOUT_RESUME: "/payment/success",
            CheckoutSource.ONBOARDING: "/onboarding?checkout=returned",
            # The phone buys from Apple; a page to return to is never opened for it.
            CheckoutSource.MOBILE_LIMIT_CARD: "/payment/success",
            CheckoutSource.MOBILE_ONBOARDING: "/payment/success",
            CheckoutSource.MOBILE_PAYWALL: "/payment/success",
            CheckoutSource.MOBILE_SETTINGS: "/payment/success",
        }

    def test_the_value_carried_over_the_wire_also_resolves(self) -> None:
        """The enum is rebuilt from the request body's string, not passed as a member."""
        assert CheckoutSource("onboarding").return_path == "/onboarding?checkout=returned"
        assert CheckoutSource("paywall_modal").return_path == "/payment/success"


# ---------------------------------------------------------------------------
# CreateSubscriptionRequest / CreateCheckoutSessionRequest
# ---------------------------------------------------------------------------


class TestCreateSubscriptionRequest:
    def test_source_is_optional_so_a_deployed_bundle_still_checks_out(self) -> None:
        request = CreateSubscriptionRequest(product_id="prod_abc123")

        assert request.source is None

    def test_source_is_coerced_from_its_wire_value(self) -> None:
        request = CreateSubscriptionRequest(product_id="prod_abc123", source="pricing_card")

        assert request.source is CheckoutSource.PRICING_CARD


class TestCreateCheckoutSessionRequest:
    def test_source_is_required(self) -> None:
        with pytest.raises(ValidationError) as exc_info:
            unchecked(CreateCheckoutSessionRequest)()

        errors = exc_info.value.errors()
        assert [(error["loc"], error["type"]) for error in errors] == [(("source",), "missing")]

    def test_billing_cycle_defaults_to_monthly(self) -> None:
        request = CreateCheckoutSessionRequest(source=CheckoutSource.PAYWALL_MODAL)

        assert request.billing_cycle is PlanDuration.MONTHLY

    def test_an_unknown_source_is_rejected(self) -> None:
        with pytest.raises(ValidationError) as exc_info:
            CreateCheckoutSessionRequest(source="carrier_pigeon")

        assert [error["loc"] for error in exc_info.value.errors()] == [("source",)]


# ---------------------------------------------------------------------------
# VerifyPaymentRequest
# ---------------------------------------------------------------------------


class TestVerifyPaymentRequest:
    def test_subscription_id_is_an_optional_hint(self) -> None:
        assert VerifyPaymentRequest().subscription_id is None

    def test_extra_fields_are_forbidden(self) -> None:
        """The client controls this body, so nothing beyond the hint is accepted."""
        with pytest.raises(ValidationError) as exc_info:
            unchecked(VerifyPaymentRequest)(subscription_id="sub_1", user_id="someone_else")

        assert [(error["loc"], error["type"]) for error in exc_info.value.errors()] == [
            (("user_id",), "extra_forbidden")
        ]


@pytest.mark.parametrize(
    "sellers",
    [{}, {"dodo_subscription_id": "sub_1", "apple_original_transaction_id": "2000000001"}],
    ids=["neither", "both"],
)
def test_a_subscription_names_exactly_one_seller(sellers: dict[str, str]) -> None:
    with pytest.raises(ValidationError) as refused:
        SubscriptionDocument.model_validate({"user_id": "u", "status": "active", **sellers})

    [error] = refused.value.errors()
    assert error["msg"] == ("Value error, a subscription is sold by exactly one of Dodo and Apple")
