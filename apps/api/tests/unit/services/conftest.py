"""Shared fixtures and test data for the payment service test suite.

test_payment_service.py covers DodoPaymentService;
test_payment_webhook_service.py covers PaymentWebhookService. Both
need the same fake user/subscription documents, the same webhook-event
payload shape, and several webhook-processing seams — declared once here so
neither file re-declares them.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.outbox_models import OutboxPayload, Owed
from app.models.payment_models import SubscriptionDocument
from app.models.user_models import UserDocument
from app.models.workflow_models import RepeatedWording
from app.services.outbox.effects import EFFECTS
from app.services.payments.payment_webhook_service import PaymentWebhookService
from shared.py.ids import new_object_id

FAKE_USER_ID = "507f1f77bcf86cd799439011"
FAKE_EMAIL = "alice@example.com"
NOW = datetime.now(UTC)

SAMPLE_SUBSCRIPTION_DOC: dict[str, Any] = {
    "id": new_object_id(),
    "dodo_subscription_id": "sub_xyz789",
    "user_id": FAKE_USER_ID,
    "product_id": "prod_abc123",
    "status": "active",
    "quantity": 1,
    "currency": "USD",
    "recurring_pre_tax_amount": 999,
    "created_at": NOW,
    "updated_at": NOW,
}

SAMPLE_SUBSCRIPTION = SubscriptionDocument.model_validate(SAMPLE_SUBSCRIPTION_DOC)

SAMPLE_USER_DOC: dict[str, Any] = {
    "id": FAKE_USER_ID,
    "email": FAKE_EMAIL,
    "name": "Alice Smith",
}


def _user(doc: dict[str, Any] | None) -> UserDocument | None:
    """Build the UserDocument the repository would return from a raw user dict."""
    if doc is None:
        return None
    return UserDocument.model_validate(doc)


def _set_user(mock_repo, doc: dict[str, Any] | None) -> None:
    val = _user(doc)
    mock_repo.get = AsyncMock(return_value=val)
    mock_repo.get_by_email = AsyncMock(return_value=val)


# ---------------------------------------------------------------------------
# Full webhook payloads
# ---------------------------------------------------------------------------

PAYMENT_DATA_PAYLOAD: dict[str, Any] = {
    "payment_id": "pay_001",
    "subscription_id": "sub_xyz789",
    "business_id": "biz_001",
    "brand_id": "brand_001",
    "customer": {
        "customer_id": "cust_001",
        "email": FAKE_EMAIL,
        "name": "Alice",
    },
    "billing": {
        "city": "NYC",
        "country": "US",
        "state": "NY",
        "street": "123 Main St",
        "zipcode": "10001",
    },
    "currency": "USD",
    "total_amount": 999,
    "settlement_amount": 999,
    "settlement_currency": "USD",
    "tax": 0,
    "settlement_tax": 0,
    "status": "succeeded",
    "payment_method": "card",
    "created_at": "2025-01-01T00:00:00Z",
    "metadata": {"user_id": FAKE_USER_ID},
}

SUBSCRIPTION_DATA_PAYLOAD: dict[str, Any] = {
    "subscription_id": "sub_xyz789",
    "product_id": "prod_abc123",
    "customer": {
        "customer_id": "cust_001",
        "email": FAKE_EMAIL,
        "name": "Alice",
    },
    "billing": {
        "city": "NYC",
        "country": "US",
        "state": "NY",
        "street": "123 Main St",
        "zipcode": "10001",
    },
    "status": "active",
    "currency": "USD",
    "quantity": 1,
    "recurring_pre_tax_amount": 999,
    "payment_frequency_count": 1,
    "payment_frequency_interval": "month",
    "subscription_period_count": 1,
    "subscription_period_interval": "month",
    "next_billing_date": "2025-02-01T00:00:00Z",
    "previous_billing_date": "2025-01-01T00:00:00Z",
    "created_at": "2025-01-01T00:00:00Z",
    "metadata": {"user_id": FAKE_USER_ID},
}

# ---------------------------------------------------------------------------
# Helpers for building webhook event dicts
# ---------------------------------------------------------------------------


def _make_webhook_event(event_type: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "business_id": "biz_001",
        "type": event_type,
        "timestamp": "2025-01-01T00:00:00Z",
        "data": data,
    }


# ---------------------------------------------------------------------------
# Fixtures shared by DodoPaymentService and PaymentWebhookService tests
# ---------------------------------------------------------------------------


@pytest.fixture
def nobody_elses_words() -> Iterator[AsyncMock]:
    """No published workflow has the text of a workflow a test creates."""
    with patch(
        "app.services.workflow.service.workflow_repository.wording_repeated_in_community",
        new=AsyncMock(return_value=RepeatedWording(title=False, description=False)),
    ) as repeated:
        yield repeated


# Webhook-service fixtures --------------------------------------------------


@pytest.fixture
def mock_webhook_plan_repository() -> Iterator[MagicMock]:
    """Mock the plan catalogue the billing writer checks a new Dodo subscription against."""
    with patch("app.services.payments.subscription_events.plan_repository") as mock_repo:
        mock_repo.get_pro_by_product_id = AsyncMock(return_value=MagicMock())
        yield mock_repo


@pytest.fixture
def mock_webhook_subscription_repository(mock_webhook_plan_repository):
    """Mock the repository behind subscription_events, the one writer of rows.

    By default the subscription already exists as an active row with no
    billing dates recorded (SAMPLE_SUBSCRIPTION), which is what every
    lifecycle event needs to find; a test about activation creating the row
    sets get_by_seller_id to return None. The user has no other active subscription.
    """
    mock_repo = MagicMock()
    mock_repo.get_by_seller_id = AsyncMock(return_value=SAMPLE_SUBSCRIPTION)
    mock_repo.get_active_for_user = AsyncMock(return_value=None)
    mock_repo.create_if_absent = AsyncMock(side_effect=lambda document: document)
    mock_repo.apply_update_by_seller_id = AsyncMock(return_value=True)
    with patch("app.services.payments.subscription_events.subscription_repository", mock_repo):
        yield mock_repo


@pytest.fixture
def mock_webhook_user_repository():
    with patch("app.services.payments.subscription_events.user_repository") as mock_repo:
        _set_user(mock_repo, SAMPLE_USER_DOC)
        yield mock_repo


@pytest.fixture
def mock_processed_webhook_repository():
    with patch("app.services.payments.webhook_delivery.processed_webhook_repository") as mock_repo:
        mock_repo.claim = AsyncMock(return_value=True)
        mock_repo.record_outcome = AsyncMock()
        yield mock_repo


@pytest.fixture
def mock_payment_capture():
    with patch("app.services.payments.charges.capture") as mock_fn:
        yield mock_fn


@pytest.fixture
def mock_track_subscription():
    with patch("app.services.payments.subscription_events.track_subscription_event") as mock_fn:
        yield mock_fn


@dataclass
class OwedEffects:
    """The outbox rows the billing reducer wrote, as their payloads, in the order it wrote them."""

    payloads: list[OutboxPayload] = field(default_factory=list)

    async def run(self, kind: type[OutboxPayload]) -> None:
        """Run the owed effects of kind through their real handlers, as the outbox drain would."""
        for payload in self.payloads:
            if isinstance(payload, kind):
                await EFFECTS[payload.effect](payload.model_dump(mode="json"))


@pytest.fixture
def owed() -> Iterator[OwedEffects]:
    """Record the outbox rows the billing reducer writes instead of writing them.

    Not autouse: this conftest is shared by every services test file. The billing test
    modules opt in via pytestmark = pytest.mark.usefixtures(...).
    """
    recorded = OwedEffects()

    async def add(owed: Sequence[Owed], *, user_id: str | None) -> int:
        recorded.payloads.extend(item.payload for item in owed)
        return len(owed)

    with patch("app.services.payments.subscription_events.outbox_repository") as repository:
        repository.add = AsyncMock(side_effect=add)
        yield recorded


@pytest.fixture
def webhook_service():
    """Create a PaymentWebhookService with a mocked webhook verifier."""
    with patch("app.services.payments.payment_webhook_service.settings") as mock_settings:
        mock_settings.DODO_WEBHOOK_PAYMENTS_SECRET = "whsec_test123"
        mock_settings.ENV = "development"
        with patch("app.services.payments.payment_webhook_service.Webhook") as mock_wh_cls:
            mock_verifier = MagicMock()
            mock_wh_cls.return_value = mock_verifier
            svc = PaymentWebhookService()
    return svc


@pytest.fixture
def webhook_side_effects_stubbed(mock_track_subscription, mock_subscription_plan_cache_drop):
    """Bundle the side effects a webhook fires that most tests only need kept in memory.

    Analytics and the plan-cache bust are requested by name where a test asserts
    on them; this bundles the pair for the tests that merely must not let them
    reach PostHog or Redis, so a signature lists what it checks rather than what
    it is avoiding.
    """
    return mock_track_subscription, mock_subscription_plan_cache_drop


@pytest.fixture
def mock_subscription_plan_cache_drop():
    """Keep the reducer's plan-cache drop out of Redis.

    Every applied subscription event drops the owner's cached tier. Not
    autouse here for the same reason as owed above — opted into via pytestmark
    in the payment webhook test module.
    """
    with patch(
        "app.services.payments.subscription_events.invalidate_plan_cache", new_callable=AsyncMock
    ) as mock_fn:
        yield mock_fn
