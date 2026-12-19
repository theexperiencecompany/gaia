"""Repro: a user who pays two checkouts ends with two ACTIVE subscriptions; cancel stops only one.

Copy into apps/api/tests/contracts/postgres/ and run with real Postgres + Redis:
    pytest -p no:xdist -s -o addopts="" test_repro_double_active.py
Real code: payment_webhook_service.process_webhook, payment_service.cancel_subscription and
get_user_subscription_status. Only Dodo's HTTP client and the post-commit effects are stubbed.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from dodopayments.types import Subscription
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.test_payment_webhook_claim import (
    _delivery,
    _rows,
    _subscription,
    effects,
)

from app.services.payments.payment_service import payment_service
from app.services.payments.payment_webhook_service import payment_webhook_service
from shared.py.ids import new_object_id

# Imported to register the fixture; `__all__` marks the re-export.
__all__ = ["effects"]


def _remote(user_id: str, dodo_id: str) -> Subscription:
    return Subscription.model_validate(
        {
            **_subscription(user_id),
            "subscription_id": dodo_id,
            "cancel_at_next_billing_date": True,
            "cancelled_at": "2026-12-06T10:00:00Z",
            "addons": [],
            "meters": [],
            "on_demand": False,
            "tax_inclusive": False,
            "trial_period_days": 0,
        }
    )


@pytest.mark.usefixtures("effects")
async def test_two_paid_checkouts_two_active_rows_cancel_stops_one(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
) -> None:
    user_id = await make_user(new_object_id())
    for n, dodo_id in enumerate(("sub_first", "sub_second")):
        delivery = _delivery(user_id)
        delivery["data"]["subscription_id"] = dodo_id  # type: ignore[index]
        result = await payment_webhook_service.process_webhook(delivery, f"wh_{n}")
        print(f"activation {dodo_id}: {result.status}")

    rows = await _rows(
        pg_engine,
        "SELECT dodo_subscription_id, status, cancel_at_next_billing_date FROM subscriptions ORDER BY 1",
    )
    print("rows after two paid checkouts:", rows)

    dodo = MagicMock()
    cancelled: list[str] = []

    def update(dodo_id: str, **_: object) -> Subscription:
        cancelled.append(dodo_id)
        return _remote(user_id, dodo_id)

    dodo.subscriptions.update.side_effect = update
    with patch.object(payment_service, "client", dodo, create=True):
        await payment_service.cancel_subscription(user_id)
    print("Dodo told to cancel:", cancelled)
    print(
        "rows after cancel:",
        await _rows(
            pg_engine,
            "SELECT dodo_subscription_id, status, cancel_at_next_billing_date FROM subscriptions ORDER BY 1",
        ),
    )
    still_renewing = await _rows(
        pg_engine,
        "SELECT dodo_subscription_id FROM subscriptions WHERE status='active' AND NOT cancel_at_next_billing_date",
    )
    print("still renewing (and billing the user):", still_renewing)
    assert len(still_renewing) == 0, "REPRODUCED: user cancelled but one subscription still renews"
