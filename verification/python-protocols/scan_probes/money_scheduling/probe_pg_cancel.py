"""Probe: the cancel endpoint's target and its refusal to report an unmirrored cancel.

Rules payments.cancel_targets_renewing_subscription and payments.user_cancel_mirrored_or_fails.
Real payment_service.cancel_subscription, subscription reducer and Postgres; only Dodo's client is stubbed.
Run: copy into apps/api/tests/contracts/postgres/ and run under test-services.sh exec.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from dodopayments.types import Subscription
from fastapi import HTTPException
import pytest
from sqlalchemy import text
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


async def _activate(user_id: str, dodo_id: str, webhook_id: str) -> None:
    delivery = _delivery(user_id)
    delivery["data"]["subscription_id"] = dodo_id  # type: ignore[index]
    await payment_webhook_service.process_webhook(delivery, webhook_id)


@pytest.mark.usefixtures("effects")
async def test_cancel_targets_the_active_row_beside_a_newer_on_hold_one(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    await _activate(user_id, "sub_old_active", "wh_1")
    await _activate(user_id, "sub_new_attempt", "wh_2")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE subscriptions SET status='on_hold', created_at=now() + interval '1 day' "
                "WHERE dodo_subscription_id='sub_new_attempt'"
            )
        )
    cancelled: list[str] = []
    dodo = MagicMock()
    dodo.subscriptions.update.side_effect = lambda dodo_id, **_: (
        cancelled.append(dodo_id) or _remote(user_id, dodo_id)
    )
    with patch.object(payment_service, "client", dodo, create=True):
        await payment_service.cancel_subscription(user_id)
    rows = await _rows(
        pg_engine,
        "SELECT dodo_subscription_id, status, cancel_at_next_billing_date FROM subscriptions ORDER BY 1",
    )
    print(f"\nDodo told to cancel {cancelled}; rows after: {rows}")
    assert cancelled == ["sub_old_active"]


@pytest.mark.usefixtures("effects", "pg_engine")
async def test_cancel_dodo_accepted_but_no_local_row_is_a_502(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    await _activate(user_id, "sub_real", "wh_1")
    dodo = MagicMock()
    dodo.subscriptions.update.side_effect = lambda _id, **_: _remote(user_id, "sub_unknown_locally")
    with patch.object(payment_service, "client", dodo, create=True):
        with pytest.raises(HTTPException) as refused:
            await payment_service.cancel_subscription(user_id)
    print(
        f"\ncancel with an unmirrored Dodo answer -> HTTP {refused.value.status_code}: {refused.value.detail}"
    )
    assert refused.value.status_code == 502
