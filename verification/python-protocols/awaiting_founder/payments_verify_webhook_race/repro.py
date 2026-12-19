"""Repro: payment verification racing the activation webhook ends in a 500 for the verify call.

Copy into apps/api/tests/contracts/postgres/ and run (real Postgres + Redis, -p no:xdist -s).
Real: process_webhook, verify_payment_completion, the unit of work, the unique index. Dodo's client
and the post-commit effects are stubbed. The webhook is parked after its INSERT (before commit),
exactly the window in which verify's own read finds no row.
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

from dodopayments.types import Subscription
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.test_payment_webhook_claim import (
    DODO_ID,
    _delivery,
    _rows,
    _subscription,
    effects,
)

from app.db.repositories.subscriptions import subscription_repository
from app.services.payments.payment_service import payment_service
from app.services.payments.payment_webhook_service import payment_webhook_service
from shared.py.ids import new_object_id

# Imported to register the fixture; `__all__` marks the re-export.
__all__ = ["effects"]


@pytest.mark.usefixtures("effects")
async def test_verify_loses_the_insert_race_and_raises(
    pg_engine: AsyncEngine,
    make_user: MakeUser,
) -> None:
    user_id = await make_user(new_object_id())
    inserted, release = asyncio.Event(), asyncio.Event()
    real_create = subscription_repository.create

    async def create_then_wait(document: object) -> object:
        row = await real_create(document)  # type: ignore[arg-type]
        inserted.set()
        await release.wait()
        return row

    remote = Subscription.model_validate(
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
    dodo = MagicMock()
    dodo.subscriptions.retrieve.return_value = remote
    with (
        patch.object(subscription_repository, "create", create_then_wait),
        patch.object(payment_service, "client", dodo, create=True),
    ):
        webhook = asyncio.create_task(
            payment_webhook_service.process_webhook(_delivery(user_id), "wh_race")
        )
        await inserted.wait()
        verify = asyncio.create_task(
            payment_service.verify_payment_completion(user_id, subscription_id=DODO_ID)
        )
        await asyncio.sleep(1.0)
        print(
            "verify blocked on the unique index while the webhook holds its INSERT:",
            not verify.done(),
        )
        release.set()
        webhook_result = await webhook
        verify_outcome = await asyncio.gather(verify, return_exceptions=True)
    print("webhook:", webhook_result.status)
    print("verify :", repr(verify_outcome[0]))
    print(
        "rows   :", await _rows(pg_engine, "SELECT dodo_subscription_id, status FROM subscriptions")
    )
    assert not isinstance(verify_outcome[0], BaseException), (
        "REPRODUCED: verify raised (endpoint answers 500)"
    )
