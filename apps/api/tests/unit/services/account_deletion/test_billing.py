"""What a leaving person still pays: to Dodo, which GAIA stops, and to Apple, which only they can."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.models.payment_models import SubscriptionDocument, SubscriptionStatus
from app.schemas.account_deletion import DeletionEnds
from app.services.account_deletion import billing, ends

UID = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 12, 24, 9, tzinfo=UTC)
MOMENT = timedelta(microseconds=1)
DAY = timedelta(days=1)
ACTIVE, ON_HOLD = SubscriptionStatus.ACTIVE, SubscriptionStatus.ON_HOLD

pytestmark = pytest.mark.unit


def _dodo(status: SubscriptionStatus, paid_until: datetime | None = None) -> SubscriptionDocument:
    return SubscriptionDocument(
        dodo_subscription_id="sub_1", user_id=UID, status=status, next_billing_date=paid_until
    )


def _apple(status: SubscriptionStatus, **fields: object) -> SubscriptionDocument:
    return SubscriptionDocument.model_validate(
        {
            "apple_original_transaction_id": "2000000001",
            "user_id": UID,
            "status": status,
            "next_billing_date": NOW + 30 * DAY,
            **fields,
        }
    )


@pytest.fixture
def held() -> Iterator[AsyncMock]:
    with (
        patch.object(
            billing.subscription_repository, "list_for_user", AsyncMock(return_value=[])
        ) as subscriptions,
        time_machine.travel(NOW, tick=False),
    ):
        yield subscriptions


@pytest.mark.parametrize(
    ("subscriptions", "until"),
    [
        ([], None),
        ([_dodo(ACTIVE, NOW + MOMENT)], NOW + MOMENT),
        ([_dodo(ACTIVE, NOW)], None),
        ([_dodo(ACTIVE)], None),
        ([_dodo(ON_HOLD, NOW + DAY)], None),
        ([_dodo(SubscriptionStatus.CANCELLED, NOW + DAY)], None),
        ([_dodo(ACTIVE, NOW + DAY), _dodo(ACTIVE, NOW + 9 * DAY)], NOW + 9 * DAY),
        # Apple's Pro never stopped, so no restore brings it back.
        ([_apple(ACTIVE)], None),
    ],
)
async def test_pro_lasts_to_the_latest_date_dodo_was_paid_for(
    subscriptions: list[SubscriptionDocument], until: datetime | None, held: AsyncMock
) -> None:
    held.return_value = subscriptions
    assert await billing.paid_until(UID) == until
    held.assert_awaited_once_with(UID)


@pytest.mark.parametrize(
    ("subscription", "charges"),
    [
        (_apple(ACTIVE), True),
        (_apple(ON_HOLD), True),
        (_apple(SubscriptionStatus.EXPIRED), False),
        (_apple(ACTIVE, cancel_at_next_billing_date=True), False),
        (_apple(ACTIVE, is_test_purchase=True), False),
        (_dodo(ACTIVE), False),
    ],
)
async def test_apple_keeps_charging_only_while_it_renews_a_real_purchase(
    subscription: SubscriptionDocument, charges: bool, held: AsyncMock
) -> None:
    held.return_value = [subscription]
    assert await billing.apple_still_charges(UID) is charges
    held.assert_awaited_once_with(UID)


async def test_gaia_stops_what_dodo_could_charge_and_nothing_of_apples(held: AsyncMock) -> None:
    active, on_hold = _dodo(ACTIVE), _dodo(ON_HOLD)
    held.return_value = [active, _apple(ACTIVE), on_hold, _dodo(SubscriptionStatus.EXPIRED)]
    assert await billing.dodo_subscriptions(UID) == [active, on_hold]


@pytest.mark.parametrize("waiting", [True, False])
async def test_someone_who_pays_apple_is_told_so_before_and_after_and_loses_nothing(
    waiting: bool, held: AsyncMock
) -> None:
    held.return_value = [_apple(ACTIVE)]
    asked = AsyncMock(had_subscription=False, connected_apps=[]) if waiting else None
    with (
        patch.object(
            ends.account_deletion_repository, "get", AsyncMock(return_value=asked)
        ) as waits,
        patch.object(
            ends.user_integration_repository, "list_for_user", AsyncMock(return_value=[])
        ) as apps,
    ):
        assert await ends.deletion_ends(UID) == DeletionEnds(
            subscription=False, apps=False, apple_subscription=True
        )
    waits.assert_awaited_once_with(UID)
    assert {call.args for call in held.await_args_list} == {(UID,)}
    assert [call.args for call in apps.await_args_list] == ([] if waiting else [(UID,)])
