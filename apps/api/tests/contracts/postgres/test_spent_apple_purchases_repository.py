"""The spent Apple purchases on real Postgres: which periods are refused, and for how long."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.constants.payments import SPENT_APPLE_PURCHASE_RETENTION
from app.db.repositories.spent_apple_purchases import spent_apple_purchase_repository as spent
from app.db.retention import purge_expired

pytestmark = pytest.mark.usefixtures("pg_engine")

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
A_MONTH = timedelta(days=30)


@pytest.mark.parametrize("order", [(NOW, NOW - A_MONTH), (NOW - A_MONTH, NOW)])
async def test_a_purchase_is_spent_up_to_its_latest_spent_period(
    order: tuple[datetime, datetime],
) -> None:
    for period_start in order:
        await spent.spend("2000000001", period_start)

    assert await spent.is_spent("2000000001", NOW - A_MONTH)
    assert await spent.is_spent("2000000001", NOW)
    assert not await spent.is_spent("2000000001", NOW + A_MONTH)
    assert not await spent.is_spent("2000000002", NOW)


async def test_a_spent_purchase_is_forgotten_once_no_period_of_it_can_still_run() -> None:
    await spent.spend("old", NOW - SPENT_APPLE_PURCHASE_RETENTION - timedelta(days=1))
    await spent.spend("yearly", NOW - timedelta(days=365 + 180))

    assert (await purge_expired(NOW))["spent_apple_purchases"] == 1

    assert not await spent.is_spent("old", NOW - A_MONTH * 30)
    assert await spent.is_spent("yearly", NOW - timedelta(days=365 + 180))
