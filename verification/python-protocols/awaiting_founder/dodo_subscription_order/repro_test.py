"""Repro (gaia-models): a newer Dodo event loses to an older one delivered after it.

Runs the REAL payment_webhook_service.process_webhook against real Postgres (pgvector:pg18 on
the M4) through the contract suite's pg_engine/make_user fixtures. Only after-commit effects
(cache drop, PostHog, account sync) are stubbed, as in test_payment_webhook_claim.py.
Run: copy into apps/api/tests/contracts/postgres/ and `mise test:one:services` it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import JsonValue
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.subscriptions import subscription_repository
from app.models.payment_models import SubscriptionDocument
from app.models.webhook_models import DodoWebhookPayload, DodoWebhookProcessingResult
from app.services.payments import subscription_events
from app.services.payments.payment_webhook_service import payment_webhook_service
from shared.py.ids import new_object_id

DODO_ID = "sub_order_repro"


def _delivery(user_id: str, kind: str, ts: str, next_billing: str) -> DodoWebhookPayload:
    data: dict[str, JsonValue] = {
        "subscription_id": DODO_ID,
        "product_id": "pdt_pro",
        "customer": {"customer_id": "cus_1", "email": "payer@example.com", "name": "P"},
        "billing": {"country": "US"},
        "status": "on_hold" if kind == "subscription.on_hold" else "active",
        "currency": "USD",
        "quantity": 1,
        "recurring_pre_tax_amount": 3000,
        "payment_frequency_count": 1,
        "payment_frequency_interval": "Month",
        "subscription_period_count": 10,
        "subscription_period_interval": "Year",
        "next_billing_date": next_billing,
        "previous_billing_date": "2026-12-05T00:00:00Z",
        "created_at": "2026-12-05T00:00:00Z",
        "metadata": {"user_id": user_id},
    }
    return {"business_id": "biz_1", "type": kind, "timestamp": ts, "data": data}


@pytest.fixture(autouse=True)
def _no_side_effects() -> Iterator[None]:
    with (
        patch.object(subscription_events, "_after_activation", AsyncMock()),
        patch.object(subscription_events, "_after_transition", AsyncMock()),
        patch("app.services.payments.payment_webhook_service.schedule_account_sync", MagicMock()),
    ):
        yield


async def _row(engine: AsyncEngine) -> tuple[object, ...]:
    async with engine.connect() as c:
        return tuple(
            (await c.execute(text("SELECT status, last_event_at FROM subscriptions"))).one()
        )


JAN = "2027-01-05T00:00:00Z"
FEB = "2027-02-05T00:00:00Z"


async def test_serial_older_on_hold_after_a_noop_active(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    p = payment_webhook_service.process_webhook
    r0 = await p(_delivery(user_id, "subscription.active", "2026-12-18T10:00:00Z", JAN), "wh0")
    print("\nactive@10:00   ->", r0.status, r0.message, await _row(pg_engine))
    r2 = await p(_delivery(user_id, "subscription.active", "2026-12-18T10:02:00Z", JAN), "wh2")
    print("active@10:02   ->", r2.status, r2.message, await _row(pg_engine))
    r1 = await p(_delivery(user_id, "subscription.on_hold", "2026-12-18T10:01:00Z", JAN), "wh1")
    print("on_hold@10:01  ->", r1.status, r1.message, await _row(pg_engine))
    assert (await _row(pg_engine))[0] == "active", "newest event (active@10:02) lost"


async def test_concurrent_older_on_hold_and_newer_renewal(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    p = payment_webhook_service.process_webhook
    await p(_delivery(user_id, "subscription.active", "2026-12-18T10:00:00Z", JAN), "wh0")

    real_get = subscription_repository.get_by_dodo_id
    both_read = asyncio.Event()
    hold_done = asyncio.Event()
    readers: list[str] = []

    async def get_by_dodo_id(dodo_id: str) -> SubscriptionDocument | None:
        row = await real_get(dodo_id)
        task = asyncio.current_task()
        assert task is not None
        name = task.get_name()
        readers.append(name)
        if len(readers) == 2:
            both_read.set()
        await both_read.wait()
        if name == "renewal":
            await hold_done.wait()  # the older on_hold commits first, then the renewal writes
        return row

    async def on_hold() -> DodoWebhookProcessingResult:
        try:
            return await p(
                _delivery(user_id, "subscription.on_hold", "2026-12-18T10:01:00Z", JAN), "wh1"
            )
        finally:
            hold_done.set()

    with patch.object(subscription_repository, "get_by_dodo_id", get_by_dodo_id):
        renewal = asyncio.create_task(
            p(_delivery(user_id, "subscription.renewed", "2026-12-18T10:02:00Z", FEB), "wh2"),
            name="renewal",
        )
        hold = asyncio.create_task(on_hold(), name="on_hold")
        r_hold, r_renew = await asyncio.gather(hold, renewal)
    print("\non_hold@10:01  ->", r_hold.status, r_hold.message)
    print("renewed@10:02  ->", r_renew.status, r_renew.message)
    print("final row      ->", await _row(pg_engine))
    assert (await _row(pg_engine))[0] == "active", "newest event (renewed@10:02) lost"
