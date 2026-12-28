"""What GAIA ends with Dodo itself: a held subscription Apple replaced, and a leaving user's.

Real: the rows, the billing writer and Postgres. Dodo is a stand-in that keeps each
subscription's status and can refuse to end one.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

from dodopayments.types import Subscription
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.test_payment_webhook_claim import _rows, _subscription

from app.constants.email import CONTACT_EMAIL
from app.constants.outbox import OutboxEffect
from app.db.repositories.subscriptions import subscription_repository
from app.models.payment_models import PlanDuration, SubscriptionDocument, SubscriptionStatus
from app.services.outbox.effects import EFFECTS
from app.services.payments import subscription_events
from app.services.payments.dodo_cancel import cancel_all_for_deletion
from app.services.payments.payment_service import payment_service
from shared.py.ids import new_object_id

ACTIVE, ON_HOLD = SubscriptionStatus.ACTIVE, SubscriptionStatus.ON_HOLD
STATUSES = (
    "SELECT coalesce(dodo_subscription_id, apple_original_transaction_id), status"
    " FROM subscriptions ORDER BY 1"
)


class FakeDodo:
    """Dodo's subscriptions, each with a status an update can move."""

    def __init__(self) -> None:
        self.status: dict[str, str] = {}
        self.ended: list[str] = []
        self.refuses: set[str] = set()
        #: Accepts the request and leaves the subscription as it was.
        self.ignores: set[str] = set()

    def _read(self, subscription_id: str) -> Subscription:
        return Subscription.model_validate(
            {
                **_subscription("unused"),
                "subscription_id": subscription_id,
                "status": self.status[subscription_id],
                # Set to end later when it was ended now: the row must not keep saying "later".
                "cancel_at_next_billing_date": True,
                "addons": [],
                "meters": [],
                "on_demand": False,
                "tax_inclusive": False,
                "trial_period_days": 0,
            }
        )

    def retrieve(self, subscription_id: str) -> Subscription:
        return self._read(subscription_id)

    def update(self, subscription_id: str, *, status: str) -> Subscription:
        if subscription_id in self.refuses:
            raise RuntimeError(f"Dodo refused {subscription_id}")
        self.ended.append(subscription_id)
        if subscription_id not in self.ignores:
            self.status[subscription_id] = status
        return self._read(subscription_id)


@pytest.fixture
def dodo() -> Iterator[FakeDodo]:
    fake = FakeDodo()
    with (
        patch.object(payment_service, "client", MagicMock(subscriptions=fake), create=True),
        patch.object(subscription_events, "_after_transition", AsyncMock()),
    ):
        yield fake


@pytest.fixture
def mailed() -> Iterator[AsyncMock]:
    with patch("app.services.email.senders.send_email", new_callable=AsyncMock) as send:
        yield send


async def _has(user_id: str, seller_id: str, status: SubscriptionStatus, **fields: object) -> None:
    key = "apple_original_transaction_id" if seller_id.startswith("2") else "dodo_subscription_id"
    await subscription_repository.create(
        SubscriptionDocument.model_validate(
            {key: seller_id, "user_id": user_id, "status": status, **fields}
        )
    )


async def _settle(user_id: str) -> None:
    await EFFECTS[OutboxEffect.SELLER_OVERLAP].run({"user_id": user_id})


async def test_buying_with_apple_ends_the_web_subscription_that_was_on_hold(
    pg_engine: AsyncEngine, make_user: MakeUser, dodo: FakeDodo, mailed: AsyncMock
) -> None:
    user_id = await make_user(new_object_id())
    await _has(user_id, "sub_held", ON_HOLD)
    await _has(user_id, "sub_old", SubscriptionStatus.EXPIRED)
    await _has(user_id, "2000000001", ACTIVE)
    dodo.status = {"sub_held": "on_hold", "sub_old": "expired"}

    await _settle(user_id)

    assert dodo.ended == ["sub_held"]
    ending_later = "SELECT count(*) FROM subscriptions WHERE cancel_at_next_billing_date"
    assert await _rows(pg_engine, ending_later) == [(0,)]
    assert await _rows(pg_engine, STATUSES) == [
        ("2000000001", "active"),
        ("sub_held", "cancelled"),
        ("sub_old", "expired"),
    ]
    mailed.assert_not_awaited()


@pytest.mark.parametrize("web", [ON_HOLD, ACTIVE])
async def test_a_test_purchase_never_touches_a_real_web_subscription(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
    dodo: FakeDodo,
    mailed: AsyncMock,
    web: SubscriptionStatus,
) -> None:
    """Regression: a free TestFlight purchase cancelled a tester's real subscription on hold for good."""
    user_id = await _payer(pg_engine, make_user)
    await _has(user_id, "sub_web", web)
    await _has(user_id, "2000000001", ACTIVE, is_test_purchase=True)
    dodo.status = {"sub_web": web.value}

    await _settle(user_id)

    assert dodo.ended == []
    assert ("sub_web", web.value) in await _rows(pg_engine, STATUSES)
    mailed.assert_not_awaited()


async def _payer(engine: AsyncEngine, make_user: MakeUser) -> str:
    user_id = await make_user(new_object_id())
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE users SET email = 'payer@example.com', name = 'Ada L' WHERE id = :id"),
            {"id": user_id},
        )
    return user_id


async def test_someone_paying_both_is_told_once_and_nothing_is_ended_for_them(
    pg_engine: AsyncEngine, make_user: MakeUser, dodo: FakeDodo, mailed: AsyncMock
) -> None:
    user_id = await _payer(pg_engine, make_user)
    await _has(user_id, "sub_web", ACTIVE)
    await _has(user_id, "2000000001", ACTIVE)

    await _settle(user_id)

    assert dodo.ended == []
    [sent] = mailed.await_args_list
    message = sent.args[0]
    assert message.to == ["payer@example.com"]
    assert (message.subject, message.reply_to) == ("You're paying for GAIA twice", CONTACT_EMAIL)
    assert CONTACT_EMAIL in message.html
    assert message.idempotency_key == "paying-twice-email:sub_web:2000000001"
    assert "https://apps.apple.com/account/subscriptions" in message.html
    assert "/settings?section=subscription" in message.html
    assert "Hey Ada," in message.html


@pytest.mark.parametrize(
    "held",
    [
        [("sub_web", ACTIVE, {})],
        [("sub_web", ON_HOLD, {}), ("2000000001", ON_HOLD, {})],
        [("2000000001", ACTIVE, {})],
        [("sub_web", ACTIVE, {"cancel_at_next_billing_date": True}), ("2000000001", ACTIVE, {})],
    ],
    ids=["web-only", "neither-paid", "apple-only", "one-already-ending"],
)
async def test_nobody_else_is_written_to_or_loses_a_subscription(
    make_user: MakeUser,
    dodo: FakeDodo,
    mailed: AsyncMock,
    held: list[tuple[str, SubscriptionStatus, dict[str, object]]],
) -> None:
    user_id = await make_user(new_object_id())
    for seller_id, status, fields in held:
        await _has(user_id, seller_id, status, **fields)

    await _settle(user_id)

    assert dodo.ended == []
    mailed.assert_not_awaited()


@pytest.mark.parametrize("is_back", [False, True])
async def test_someone_whose_apple_plan_ended_is_told_the_web_price_unless_back_on_pro(
    pg_engine: AsyncEngine, make_user: MakeUser, mailed: AsyncMock, is_back: bool
) -> None:
    user_id = await _payer(pg_engine, make_user)
    await _has(user_id, "2000000001", SubscriptionStatus.EXPIRED)
    # Free Pro from a test purchase is not being back.
    await _has(user_id, "2000000002", ACTIVE, is_test_purchase=True)
    if is_back:
        await _has(user_id, "sub_web", ACTIVE)
    plan = MagicMock(amount=3000, currency="USD")

    with patch.object(payment_service, "get_pro_plan", AsyncMock(return_value=plan)) as priced:
        await EFFECTS[OutboxEffect.APPLE_ENDED_EMAIL].run(
            {"user_id": user_id, "subscription_id": "2000000001"}
        )

    if is_back:
        mailed.assert_not_awaited()
        return
    [sent] = mailed.await_args_list
    message = sent.args[0]
    assert message.to == ["payer@example.com"]
    priced.assert_awaited_once_with(PlanDuration.MONTHLY)
    assert (message.subject, message.reply_to) == (
        "Your GAIA Pro through Apple has ended",
        CONTACT_EMAIL,
    )
    assert CONTACT_EMAIL in message.html
    assert message.idempotency_key == "apple-ended-email:2000000001"
    assert "30.00 USD a month" in message.html
    assert "/pricing" in message.html
    assert "Hey Ada," in message.html


async def test_a_leaving_user_is_billed_by_dodo_for_nothing_more(
    pg_engine: AsyncEngine, make_user: MakeUser, dodo: FakeDodo
) -> None:
    user_id, neighbour = await make_user(new_object_id()), await make_user(new_object_id())
    await _has(user_id, "sub_1", ACTIVE)
    await _has(user_id, "sub_2", ON_HOLD)
    await _has(user_id, "sub_3", ACTIVE)
    await _has(user_id, "sub_4", SubscriptionStatus.FAILED)
    await _has(user_id, "2000000001", ACTIVE)
    await _has(neighbour, "sub_9", ACTIVE)
    # Ended in Dodo's dashboard, and that webhook never arrived.
    dodo.status = {"sub_1": "active", "sub_2": "on_hold", "sub_3": "cancelled"}

    assert await cancel_all_for_deletion(user_id) == 3

    assert sorted(dodo.ended) == ["sub_1", "sub_2"]
    assert await _rows(pg_engine, STATUSES) == [
        ("2000000001", "active"),
        ("sub_1", "cancelled"),
        ("sub_2", "cancelled"),
        ("sub_3", "cancelled"),
        ("sub_4", "failed"),
        ("sub_9", "active"),
    ]


async def test_a_subscription_dodo_would_not_end_stops_the_deletion_after_the_others(
    make_user: MakeUser, dodo: FakeDodo
) -> None:
    user_id = await make_user(new_object_id())
    for seller_id in ("sub_1", "sub_2", "sub_3"):
        await _has(user_id, seller_id, ACTIVE)
    dodo.status = dict.fromkeys(("sub_1", "sub_2", "sub_3"), "active")
    dodo.refuses, dodo.ignores = {"sub_2"}, {"sub_3"}

    with pytest.raises(ExceptionGroup, match="^Dodo did not end every subscription") as stopped:
        await cancel_all_for_deletion(user_id)

    assert dodo.status["sub_1"] == "cancelled"
    assert sorted(str(error) for error in stopped.value.exceptions) == [
        "Dodo refused sub_2",
        "Dodo still has sub_3 as active",
    ]
