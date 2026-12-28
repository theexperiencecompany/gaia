"""Production with no App Store app id: nobody who pays on the web can tell Apple's code is there.

Real: the webhook handler, the billing writer, the outbox and its effects, and Postgres. Dodo's
client, the mailer and the workflow queue are recorded, so a call to any of them shows.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.test_payment_webhook_claim import _delivery, _rows

from app.config.deployment import DeploymentKind, baseline_profile
from app.config.settings import settings
from app.models.payment_models import PlanType, Seller
from app.services.outbox.effects import EFFECTS, OutboxEffect
from app.services.payments.payment_service import DodoPaymentService, payment_service
from app.services.payments.payment_webhook_service import payment_webhook_service
from app.workers.tasks.apple_notification_tasks import replay_missed_apple_notifications
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pro_plan")


@pytest.fixture(autouse=True)
def dodo() -> Iterator[MagicMock]:
    """Production without APPLE_APP_ID; yields Dodo's client."""
    client = MagicMock()
    with (
        patch.object(type(settings), "deployment", baseline_profile(DeploymentKind.PRODUCTION)),
        patch.object(settings, "APPLE_APP_ID", None),
        patch.object(payment_service, "client", client, create=True),
        patch("app.services.payments.charges.capture"),
        patch("app.services.payments.subscription_events.track_subscription_event"),
        patch("app.services.payments.subscription_events.identify_user"),
        patch("app.services.payments.subscription_events.invalidate_plan_cache", AsyncMock()),
        patch("app.services.payments.webhook_delivery.schedule_account_sync", MagicMock()),
    ):
        yield client


async def test_the_daily_job_asks_apple_nothing() -> None:
    with patch.object(httpx.AsyncClient, "request", AsyncMock()) as asked:
        assert await replay_missed_apple_notifications({}) == "replayed=0"
    asked.assert_not_awaited()


async def test_a_web_buyers_whole_life_is_the_one_it_was(
    pg_engine: AsyncEngine, make_user: MakeUser, dodo: MagicMock
) -> None:
    user_id = await make_user(new_object_id())
    billing = DodoPaymentService()
    seen = []
    with (
        patch.object(billing, "get_plans", AsyncMock(return_value=[])),
        patch("app.services.email.senders.send_email", new_callable=AsyncMock) as mailed,
    ):
        for minute, kind in enumerate(("active", "on_hold", "active", "expired")):
            told = _delivery(user_id, f"subscription.{kind}")
            told["timestamp"] = (datetime.now(UTC) + timedelta(minutes=minute)).isoformat()
            await payment_webhook_service.process_webhook(told, f"wh_{minute}")
            # What a second seller would bring, run as the outbox runs it.
            await EFFECTS[OutboxEffect.SELLER_OVERLAP].run({"user_id": user_id})
            status = await billing.get_user_subscription_status(user_id)
            seen.append((status.plan_type, status.status, status.seller, status.also_paying))

    assert seen == [
        (PlanType.PRO, "active", Seller.DODO, None),
        (PlanType.FREE, "on_hold", Seller.DODO, None),
        (PlanType.PRO, "active", Seller.DODO, None),
        (PlanType.FREE, "expired", Seller.DODO, None),
    ]
    assert dodo.mock_calls == []
    mailed.assert_not_awaited()
    apple = "SELECT count(*) FROM outbox WHERE effect = 'apple_ended_email'"
    assert await _rows(pg_engine, apple) == [(0,)]
