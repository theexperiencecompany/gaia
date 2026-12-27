"""Billing changes on real Postgres, from the signed-off Dodo delivery to what the user is left with.

Regressions: a lapse paused every workflow of someone still paying through another subscription,
and a cancellation taken back in Dodo's portal showed as "Cancelling" for good.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import JsonValue
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.test_payment_webhook_claim import _rows, _subscription

from app.constants.outbox import OutboxEffect
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.workflows import workflow_repository
from app.models.webhook_models import WebhookProcessingStatus
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument, WorkflowStep
from app.services.outbox import effects
from app.services.outbox.drain import drain_outbox
from app.services.payments import subscription_events
from app.services.payments.payment_webhook_service import payment_webhook_service
from shared.py.ids import new_object_id

FIRST = "sub_first"
SECOND = "sub_second"
CANCELLED_AT = "2026-12-10T00:00:00Z"

pytestmark = pytest.mark.usefixtures("pro_plan")


@pytest.fixture(autouse=True)
def _only_the_automation_effect_runs() -> Iterator[None]:
    """Keep the workflow pause and resume real; stub what mails, queues or captures."""
    stubbed = {
        effect: AsyncMock()
        for effect in (
            OutboxEffect.SUBSCRIPTION_WELCOME_EMAIL,
            OutboxEffect.INBOX_DESK_PROVISION,
            OutboxEffect.PAID_PERSON_SYNC,
            OutboxEffect.SELLER_OVERLAP,
        )
    }
    with (
        patch.dict(effects.EFFECTS, stubbed),
        patch.object(subscription_events, "_after_activation", AsyncMock()),
        patch.object(subscription_events, "_after_transition", AsyncMock()),
        patch("app.services.payments.webhook_delivery.schedule_account_sync", MagicMock()),
    ):
        yield


async def _deliver(
    user_id: str, kind: str, day: int, subscription_id: str = FIRST, **data: JsonValue
) -> WebhookProcessingStatus:
    result = await payment_webhook_service.process_webhook(
        {
            "business_id": "biz_1",
            "type": kind,
            "timestamp": f"2026-12-{day:02d}T00:00:00Z",
            "data": {
                **_subscription(user_id),
                "subscription_id": subscription_id,
                "cancel_at_next_billing_date": False,
                **data,
            },
        },
        f"wh_{subscription_id}_{kind}_{day}",
    )
    # One pass runs one automation move per user, in order, so drain until nothing is due.
    while (await drain_outbox()).total():
        pass
    return result.status


async def _workflow(user_id: str) -> str:
    step = WorkflowStep(id="s1", title="step", category="general", description="d")
    created = await workflow_repository.create(
        WorkflowDocument(
            user_id=user_id,
            title="Morning triage",
            prompt="do the thing",
            steps=[step],
            trigger_config=TriggerConfig(type=TriggerType.MANUAL),
            delivery=WorkflowDelivery.NOW,
        )
    )
    return created.id


async def _is_on(workflow_id: str) -> bool:
    stored = await workflow_repository.get(workflow_id)
    assert stored is not None
    return stored.activated


@pytest.mark.regression
async def test_a_lapse_leaves_the_automation_of_someone_still_paying_alone(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    workflow_id = await _workflow(user_id)
    await _deliver(user_id, "subscription.active", 5)
    await _deliver(user_id, "subscription.active", 6, SECOND)

    await _deliver(user_id, "subscription.expired", 7)

    assert await _rows(
        pg_engine, "SELECT dodo_subscription_id, status FROM subscriptions ORDER BY 1"
    ) == [(FIRST, "expired"), (SECOND, "active")]
    assert await _is_on(workflow_id)


async def test_the_last_lapse_pauses_and_a_return_resumes(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    workflow_id = await _workflow(user_id)
    await _deliver(user_id, "subscription.active", 5)
    await _deliver(user_id, "subscription.active", 6, SECOND)
    await _deliver(user_id, "subscription.expired", 7)

    await _deliver(user_id, "subscription.on_hold", 8, SECOND)
    assert not await _is_on(workflow_id)

    await _deliver(user_id, "subscription.renewed", 9, SECOND)
    assert await _is_on(workflow_id)


@pytest.mark.regression
@pytest.mark.parametrize("kind", ["subscription.reactivated", "subscription.renewed"])
async def test_a_cancellation_taken_back_no_longer_shows_as_cancelling(
    pg_engine: AsyncEngine, make_user: MakeUser, kind: str
) -> None:
    user_id = await make_user(new_object_id())
    await _deliver(user_id, "subscription.active", 5)
    await _deliver(
        user_id,
        "subscription.cancelled",
        10,
        cancel_at_next_billing_date=True,
        cancelled_at=CANCELLED_AT,
    )
    state = "SELECT status, cancel_at_next_billing_date, cancelled_at IS NULL FROM subscriptions"
    assert await _rows(pg_engine, state) == [("active", True, False)]

    status = await _deliver(user_id, kind, 11, next_billing_date="2027-02-05T00:00:00Z")

    assert status is WebhookProcessingStatus.PROCESSED
    assert await _rows(pg_engine, state) == [("active", False, True)]


async def test_an_old_reactivation_does_not_undo_a_newer_cancel(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    user_id = await make_user(new_object_id())
    await _deliver(user_id, "subscription.active", 5)
    await _deliver(user_id, "subscription.cancelled", 10, cancel_at_next_billing_date=True)

    status = await _deliver(user_id, "subscription.reactivated", 9)

    assert status is WebhookProcessingStatus.IGNORED
    assert await _rows(pg_engine, "SELECT cancel_at_next_billing_date FROM subscriptions") == [
        (True,)
    ]
