"""Two reports of one subscription, in any order or at once, leave what the newest one says.

Regressions: an event that changed nothing did not move the row's clock, so an older one delivered
after it won; and confirming a payment while the webhook was writing the same subscription raised.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from unittest.mock import MagicMock, patch

from dodopayments.types import Subscription
from pydantic import JsonValue
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser, await_lock_wait
from tests.contracts.postgres.test_payment_webhook_claim import (
    DODO_ID,
    _delivery,
    _rows,
    _subscription,
    effects,
)

from app.db.repositories.subscriptions import subscription_repository
from app.models.payment_models import PaymentVerificationResponse
from app.models.webhook_models import DodoWebhookProcessingResult, WebhookProcessingStatus
from app.services.payments.payment_service import payment_service
from app.services.payments.payment_webhook_service import payment_webhook_service
from shared.py.ids import new_object_id

# Imported to register the fixture; `__all__` marks the re-export.
__all__ = ["effects"]

pytestmark = pytest.mark.usefixtures("effects")

LATER_PERIOD = "2027-02-05T00:00:00Z"
STATE = "SELECT status, to_char(last_event_at AT TIME ZONE 'UTC', 'HH24:MI') FROM subscriptions"


async def _deliver(
    user_id: str, kind: str, minute: int, **data: JsonValue
) -> DodoWebhookProcessingResult:
    body = _delivery(user_id, kind)
    fields = body["data"]
    assert isinstance(fields, dict)
    return await payment_webhook_service.process_webhook(
        {**body, "timestamp": f"2026-12-18T10:{minute:02d}:00Z", "data": {**fields, **data}},
        f"wh_{kind}_{minute}",
    )


async def _while_the_first_is_uncommitted(
    engine: AsyncEngine,
    write: str,
    first: Callable[[], Coroutine[object, object, DodoWebhookProcessingResult]],
    second: Callable[[], Coroutine[object, object, object]],
) -> tuple[object, object]:
    """Hold first between its write and its commit until second is waiting on it."""
    written, release = asyncio.Event(), asyncio.Event()
    real_write = getattr(subscription_repository, write)

    async def write_then_hold(*args: object, **kwargs: object) -> object:
        outcome = await real_write(*args, **kwargs)
        if not written.is_set():
            written.set()
            await release.wait()
        return outcome

    with patch.object(subscription_repository, write, write_then_hold):
        leading = asyncio.create_task(first())
        await written.wait()
        following = asyncio.create_task(second())
        await await_lock_wait(engine)
        release.set()
        return await leading, await following


@pytest.mark.regression
async def test_an_older_event_after_one_that_changed_nothing_does_not_win(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    await _deliver(user_id, "subscription.active", 0)
    unchanged = await _deliver(user_id, "subscription.active", 2)

    late = await _deliver(user_id, "subscription.on_hold", 1)

    assert unchanged.message == "Subscription already in this state"
    assert late.status is WebhookProcessingStatus.IGNORED
    assert await _rows(pg_engine, STATE) == [("active", "10:02")]


@pytest.mark.regression
async def test_a_renewal_racing_an_older_hold_leaves_the_payer_active(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    await _deliver(user_id, "subscription.active", 0)

    held, renewed = await _while_the_first_is_uncommitted(
        pg_engine,
        "apply_update_by_dodo_id",
        lambda: _deliver(user_id, "subscription.on_hold", 1),
        lambda: _deliver(user_id, "subscription.renewed", 2, next_billing_date=LATER_PERIOD),
    )

    assert isinstance(held, DodoWebhookProcessingResult)
    assert isinstance(renewed, DodoWebhookProcessingResult)
    assert (held.status, renewed.status) == ("processed", "processed")
    assert await _rows(pg_engine, STATE) == [("active", "10:02")]


async def test_confirming_a_payment_while_its_webhook_lands_succeeds(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    """Someone who just paid saw "Failed to verify payment" when the two met."""
    user_id = await make_user(new_object_id())
    dodo = MagicMock()
    dodo.subscriptions.retrieve.return_value = Subscription.model_validate(
        {
            **_subscription(user_id),
            "cancel_at_next_billing_date": False,
            "addons": [],
            "meters": [],
            "on_demand": False,
            "tax_inclusive": False,
            "trial_period_days": 0,
        }
    )

    with patch.object(payment_service, "client", dodo, create=True):
        webhook, confirmed = await _while_the_first_is_uncommitted(
            pg_engine,
            "create_if_absent",
            lambda: _deliver(user_id, "subscription.active", 0),
            lambda: payment_service.verify_payment_completion(user_id, subscription_id=DODO_ID),
        )

    assert isinstance(webhook, DodoWebhookProcessingResult)
    assert webhook.status is WebhookProcessingStatus.PROCESSED
    assert isinstance(confirmed, PaymentVerificationResponse)
    assert confirmed.payment_completed
    assert await _rows(pg_engine, "SELECT dodo_subscription_id, status FROM subscriptions") == [
        (DODO_ID, "active")
    ]


async def test_two_activations_at_once_are_both_accepted_and_leave_one_row(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())

    outcomes = await _while_the_first_is_uncommitted(
        pg_engine,
        "create_if_absent",
        lambda: _deliver(user_id, "subscription.active", 1),
        lambda: _deliver(user_id, "subscription.active", 2),
    )

    assert [o.message for o in outcomes if isinstance(o, DodoWebhookProcessingResult)] == [
        "Subscription activated",
        "Subscription already in this state",
    ]
    assert await _rows(pg_engine, STATE) == [("active", "10:02")]
    welcomes = "SELECT count(*) FROM outbox WHERE effect = 'subscription_welcome_email'"
    assert await _rows(pg_engine, welcomes) == [(1,)]


async def test_reading_a_subscription_waits_for_nobody_unless_asked_to(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    """A page reading the plan must not hang behind a webhook that is still deciding."""
    user_id = await make_user(new_object_id())
    await _deliver(user_id, "subscription.active", 0)

    async with pg_engine.begin() as webhook:
        await webhook.execute(text("SELECT 1 FROM subscriptions FOR UPDATE"))
        async with asyncio.timeout(5):
            row = await subscription_repository.get_by_dodo_id(DODO_ID)

    assert row is not None and row.user_id == user_id
