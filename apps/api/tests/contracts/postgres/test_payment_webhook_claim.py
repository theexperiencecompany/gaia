"""A Dodo delivery's claim, subscription write and outcome commit together or not at all.

Regression: the claim used to be its own committed write, released by an except clause if the
handler raised. A crash the except could not see (a cancelled request, a killed process) left
the claim behind, so Dodo's redelivery was refused as "already processed" and the subscription
was never written. Real Postgres; only the post-commit side effects are recorded, not run.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import json
from unittest.mock import AsyncMock, MagicMock, patch

from dodopayments.types import Subscription
from pydantic import JsonValue
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.payment_models import Seller
from app.models.webhook_models import (
    DodoWebhookPayload,
    PaymentDeliveryResult,
    WebhookProcessingStatus,
)
from app.services.payments import subscription_events
from app.services.payments.payment_service import payment_service
from app.services.payments.payment_webhook_service import payment_webhook_service
from shared.py.ids import new_object_id

DODO_ID = "sub_claim_regression"


pytestmark = pytest.mark.usefixtures("pro_plan")


def _subscription(
    user_id: str, metadata: dict[str, JsonValue] | None = None
) -> dict[str, JsonValue]:
    return {
        "subscription_id": DODO_ID,
        "product_id": "pdt_pro",
        "customer": {"customer_id": "cus_1", "email": "payer@example.com", "name": "P"},
        "billing": {"country": "US"},
        "status": "active",
        "currency": "USD",
        "quantity": 1,
        "recurring_pre_tax_amount": 3000,
        "payment_frequency_count": 1,
        "payment_frequency_interval": "Month",
        "subscription_period_count": 10,
        "subscription_period_interval": "Year",
        "next_billing_date": "2027-01-05T00:00:00Z",
        "previous_billing_date": "2026-12-05T00:00:00Z",
        "created_at": "2026-12-05T00:00:00Z",
        "metadata": {"user_id": user_id} if metadata is None else metadata,
    }


def _delivery(
    user_id: str,
    webhook_type: str = "subscription.active",
    *,
    metadata: dict[str, JsonValue] | None = None,
    is_ending: bool = False,
    product_id: str = "pdt_pro",
) -> DodoWebhookPayload:
    return {
        "business_id": "biz_1",
        "type": webhook_type,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data": {
            **_subscription(user_id, metadata),
            "product_id": product_id,
            "cancel_at_next_billing_date": is_ending,
        },
    }


async def _rows(engine: AsyncEngine, sql: str) -> list[tuple[object, ...]]:
    async with engine.connect() as connection:
        return [tuple(row) for row in await connection.execute(text(sql))]


@pytest.fixture
def effects() -> Iterator[dict[str, MagicMock]]:
    """Record the post-commit effects instead of mailing, capturing and queueing for real."""
    recorded: dict[str, MagicMock] = {
        "activation": AsyncMock(),
        "transition": AsyncMock(),
        "account_sync": MagicMock(),
    }
    with (
        patch.object(subscription_events, "_after_activation", recorded["activation"]),
        patch.object(subscription_events, "_after_transition", recorded["transition"]),
        patch(
            "app.services.payments.webhook_delivery.schedule_account_sync",
            recorded["account_sync"],
        ),
    ):
        yield recorded


async def _crash_during_the_write(crash: BaseException, user_id: str) -> PaymentDeliveryResult:
    with patch.object(subscription_repository, "create_if_absent", AsyncMock(side_effect=crash)):
        return await payment_webhook_service.process_webhook(_delivery(user_id), "wh_crash")


async def _the_redelivery_lands(
    engine: AsyncEngine, user_id: str, effects: dict[str, MagicMock]
) -> None:
    assert await _rows(engine, "SELECT webhook_id FROM processed_webhooks") == []
    assert await _rows(engine, "SELECT id FROM subscriptions") == []
    effects["activation"].assert_not_awaited()

    redelivered = await payment_webhook_service.process_webhook(_delivery(user_id), "wh_crash")

    assert redelivered.status == WebhookProcessingStatus.PROCESSED
    assert await _rows(engine, "SELECT webhook_id, status, message FROM processed_webhooks") == [
        ("wh_crash", "processed", "Subscription activated")
    ]
    assert await _rows(
        engine, "SELECT dodo_subscription_id, user_id, status FROM subscriptions"
    ) == [(DODO_ID, user_id, "active")]
    effects["activation"].assert_awaited_once()
    effects["account_sync"].assert_called_once_with(user_id)


@pytest.mark.regression
@pytest.mark.parametrize("crash", [asyncio.CancelledError, SystemExit])
async def test_a_crash_no_except_sees_leaves_nothing_and_the_redelivery_lands(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    effects: dict[str, MagicMock],
    crash: type[BaseException],
) -> None:
    user_id = await make_user(new_object_id())

    with pytest.raises(crash):
        await _crash_during_the_write(crash(), user_id)

    await _the_redelivery_lands(pg_engine, user_id, effects)


@pytest.mark.regression
async def test_a_failed_write_is_reported_failed_and_the_redelivery_lands(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    user_id = await make_user(new_object_id())

    failed = await _crash_during_the_write(RuntimeError("database went away"), user_id)

    assert failed.status == WebhookProcessingStatus.FAILED
    await _the_redelivery_lands(pg_engine, user_id, effects)


async def test_a_processed_delivery_is_refused_on_replay(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    user_id = await make_user(new_object_id())

    first = await payment_webhook_service.process_webhook(_delivery(user_id), "wh_replay")
    replay = await payment_webhook_service.process_webhook(_delivery(user_id), "wh_replay")

    assert first.status == WebhookProcessingStatus.PROCESSED
    assert (replay.status, replay.message) == (
        WebhookProcessingStatus.IGNORED,
        "Webhook already processed",
    )
    assert len(await _rows(pg_engine, "SELECT id FROM subscriptions")) == 1
    effects["activation"].assert_awaited_once()


async def test_racing_redeliveries_of_one_webhook_activate_once(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    user_id = await make_user(new_object_id())

    results = await asyncio.gather(
        *(payment_webhook_service.process_webhook(_delivery(user_id), "wh_race") for _ in range(6))
    )

    statuses = sorted(result.status for result in results)
    assert statuses.count(WebhookProcessingStatus.PROCESSED) == 1
    assert set(statuses) <= {WebhookProcessingStatus.PROCESSED, WebhookProcessingStatus.IGNORED}
    assert len(await _rows(pg_engine, "SELECT id FROM subscriptions")) == 1
    effects["activation"].assert_awaited_once()


async def test_racing_deliveries_of_one_activation_under_different_ids_keep_one_subscription(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    user_id = await make_user(new_object_id())

    await asyncio.gather(
        *(
            payment_webhook_service.process_webhook(_delivery(user_id), f"wh_twin_{n}")
            for n in range(4)
        )
    )

    assert await _rows(
        pg_engine, "SELECT dodo_subscription_id, user_id, status FROM subscriptions"
    ) == [(DODO_ID, user_id, "active")]
    effects["activation"].assert_awaited_once()


async def test_a_renewal_before_its_activation_is_deferred_and_keeps_no_claim(
    pg_engine: AsyncEngine, effects: dict[str, MagicMock]
) -> None:
    result = await payment_webhook_service.process_webhook(
        _delivery(new_object_id(), "subscription.renewed"), "wh_early"
    )

    assert result.status == WebhookProcessingStatus.DEFERRED
    assert await _rows(pg_engine, "SELECT webhook_id FROM processed_webhooks") == []


async def test_an_activation_for_no_known_user_is_abandoned_and_keeps_no_claim(
    pg_engine: AsyncEngine, effects: dict[str, MagicMock]
) -> None:
    delivery = _delivery(new_object_id(), metadata={})

    with patch.object(user_repository, "get_by_email", AsyncMock(return_value=None)):
        result = await payment_webhook_service.process_webhook(delivery, "wh_nobody")

    assert result.status == WebhookProcessingStatus.ABANDONED
    assert await _rows(pg_engine, "SELECT webhook_id FROM processed_webhooks") == []


async def test_an_activation_for_a_product_that_is_not_a_plan_writes_no_subscription(
    pg_engine: AsyncEngine, effects: dict[str, MagicMock]
) -> None:
    delivery = _delivery(new_object_id(), product_id="pdt_sticker_pack")

    result = await payment_webhook_service.process_webhook(delivery, "wh_sticker")

    assert result.status == WebhookProcessingStatus.ABANDONED
    assert await _rows(pg_engine, "SELECT id FROM subscriptions") == []
    assert await _rows(pg_engine, "SELECT webhook_id FROM processed_webhooks") == []
    effects["activation"].assert_not_awaited()


async def test_the_cancel_path_keeps_every_timestamp_a_timestamp(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    """decisions.yaml suspected this path (model_dump(mode="json")) of writing string dates; it does not."""
    user_id = await make_user(new_object_id())
    await payment_webhook_service.process_webhook(_delivery(user_id), "wh_activate")
    activated = await subscription_repository.get_by_seller_id(Seller.DODO, DODO_ID)
    assert activated is not None and activated.updated_at is not None
    remote = Subscription.model_validate(
        {
            **_subscription(user_id),
            "cancel_at_next_billing_date": True,
            "cancelled_at": "2026-12-06T10:00:00Z",
            "addons": [],
            "meters": [],
            "on_demand": False,
            "tax_inclusive": False,
            "trial_period_days": 0,
        }
    )

    dodo = MagicMock()
    dodo.subscriptions.update.return_value = remote
    with patch.object(payment_service, "client", dodo, create=True):
        await payment_service.cancel_subscription(user_id)

    ((created_type, updated_type, created_at, updated_at, scheduled, status),) = await _rows(
        pg_engine,
        "SELECT pg_typeof(created_at)::text, pg_typeof(updated_at)::text, created_at,"
        " updated_at, cancel_at_next_billing_date, status FROM subscriptions",
    )
    assert (created_type, updated_type) == ("timestamp with time zone", "timestamp with time zone")
    assert created_at == activated.created_at
    assert isinstance(updated_at, datetime) and updated_at >= activated.updated_at
    assert (scheduled, status) == (True, "active")
    effects["transition"].assert_awaited_once()


def _payment(user_id: str, **overrides: JsonValue) -> dict[str, JsonValue]:
    return {
        "payment_id": "pay_1",
        "subscription_id": DODO_ID,
        "business_id": "biz_1",
        "brand_id": "brand_1",
        "customer": {"customer_id": "cus_1", "email": "payer@example.com", "name": "P"},
        "billing": {"country": "IN"},
        "currency": "INR",
        "total_amount": 299900,
        "settlement_amount": 3500,
        "settlement_currency": "USD",
        "card_last_four": "4242",
        "created_at": "2026-12-05T00:00:00Z",
        "metadata": {"user_id": user_id},
        **overrides,
    }


def _payment_delivery(
    webhook_type: str, user_id: str, **overrides: JsonValue
) -> DodoWebhookPayload:
    return {
        "business_id": "biz_1",
        "type": webhook_type,
        "timestamp": "2026-12-05T10:30:00Z",
        "data": _payment(user_id, **overrides),
    }


async def test_a_failed_payment_leaves_its_billing_record_on_the_claim(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    user_id = await make_user(new_object_id())

    result = await payment_webhook_service.process_webhook(
        _payment_delivery("payment.failed", user_id, error_code="CARD_DECLINED"), "wh_declined"
    )

    assert result.status == WebhookProcessingStatus.PROCESSED
    assert await _rows(
        pg_engine,
        "SELECT user_id, amount_minor, currency, error_code, occurred_at, status"
        " FROM processed_webhooks WHERE webhook_id = 'wh_declined'",
    ) == [
        (
            user_id,
            299900,
            "INR",
            "CARD_DECLINED",
            datetime(2026, 12, 5, 10, 30, tzinfo=UTC),
            "processed",
        )
    ]


async def test_a_payment_record_holds_no_card_data_or_customer_email(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    user_id = await make_user(new_object_id())

    await payment_webhook_service.process_webhook(
        _payment_delivery("payment.succeeded", user_id), "wh_clean"
    )

    ((row,),) = await _rows(
        pg_engine,
        "SELECT row_to_json(w)::text FROM processed_webhooks w WHERE webhook_id = 'wh_clean'",
    )
    # Whole values: four digits also turn up by chance inside an id or a timestamp.
    assert "4242" not in json.loads(str(row)).values()
    assert "payer@example.com" not in str(row)


async def test_a_subscription_event_records_its_owner_and_no_amount(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    user_id = await make_user(new_object_id())

    await payment_webhook_service.process_webhook(_delivery(user_id), "wh_sub_record")

    assert await _rows(
        pg_engine,
        "SELECT user_id, amount_minor, currency, error_code FROM processed_webhooks"
        " WHERE webhook_id = 'wh_sub_record'",
    ) == [(user_id, None, None, None)]


async def test_an_unknown_payer_still_lands_the_payment(
    pg_engine: AsyncEngine, effects: dict[str, MagicMock]
) -> None:
    result = await payment_webhook_service.process_webhook(
        _payment_delivery("payment.succeeded", new_object_id()), "wh_stranger"
    )

    assert result.status == WebhookProcessingStatus.PROCESSED
    assert await _rows(
        pg_engine,
        "SELECT user_id, amount_minor FROM processed_webhooks WHERE webhook_id = 'wh_stranger'",
    ) == [(None, 299900)]


async def test_an_activation_keeps_the_discount_it_was_bought_with(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    user_id = await make_user(new_object_id())
    delivery = _delivery(user_id)
    delivery["data"] = {**_subscription(user_id), "discount_id": "dis_launch"}

    await payment_webhook_service.process_webhook(delivery, "wh_discounted")

    assert await _rows(pg_engine, "SELECT discount_id FROM subscriptions") == [("dis_launch",)]


async def test_a_renewal_that_omits_the_discount_keeps_the_stored_one(
    pg_engine: AsyncEngine, make_user: MakeUser, effects: dict[str, MagicMock]
) -> None:
    user_id = await make_user(new_object_id())
    activation = _delivery(user_id)
    activation["data"] = {**_subscription(user_id), "discount_id": "dis_launch"}
    await payment_webhook_service.process_webhook(activation, "wh_first")
    renewal = _delivery(user_id, "subscription.renewed")
    renewal["timestamp"] = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    await payment_webhook_service.process_webhook(renewal, "wh_renewed")

    assert await _rows(pg_engine, "SELECT discount_id FROM subscriptions") == [("dis_launch",)]
