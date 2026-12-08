"""Contract test: a connect reaches the learner's queue once, seen from the service down.

The repository's own contract proves one conditional write decides the transition, and the
service's unit tests prove it publishes only that transition. Neither runs them together
against a real database, so neither can show that two callbacks landing at once queue one
run — which is the property the learner's "exactly one first run" rests on.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

from motor.motor_asyncio import AsyncIOMotorCollection
import pytest

from app.constants.integrations import IntegrationStatus
from app.models.integration_models import UserIntegrationDocument
from app.services.integrations import user_integration_status
from app.services.integrations.user_integration_status import update_user_integration_status

# The rename tool reports analytics, whose user id must be a Mongo ObjectId.
OWNER_ID = "6812f0b3c9a14e2b7d5a91cc"
INTEGRATION_ID = "gmail"
CALLBACKS = 8


def _record(status: str) -> dict[str, object]:
    return {
        "user_id": OWNER_ID,
        "integration_id": INTEGRATION_ID,
        "status": status,
        "created_at": datetime.now(UTC),
    }


@pytest.fixture
async def connected_index(raw_collection: AsyncIOMotorCollection) -> AsyncIOMotorCollection:
    """Create the unique index production has: it turns the losing upsert into a re-auth."""
    await raw_collection.create_index(
        [("user_id", 1), ("integration_id", 1)],
        unique=True,
        name="user_integration_unique",
    )
    return raw_collection


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Record what reaches the two queues a connect feeds, without an ARQ pool to feed them to."""
    learner = AsyncMock()
    dispatch = AsyncMock()
    monkeypatch.setattr("app.services.todos.app_learner_hooks.enqueue_worker_job", learner)
    monkeypatch.setattr("app.services.integrations.integration_events.enqueue_worker_job", dispatch)
    monkeypatch.setattr(user_integration_status, "schedule_user_integrations_sync", MagicMock())
    monkeypatch.setattr(user_integration_status, "announce_integration_changed", AsyncMock())
    monkeypatch.setattr(user_integration_status, "report_wait_met", AsyncMock())
    return MagicMock(learner=learner, dispatch=dispatch)


async def _callbacks(count: int = CALLBACKS) -> list[bool]:
    return list(
        await asyncio.gather(
            *(
                update_user_integration_status(
                    OWNER_ID, INTEGRATION_ID, IntegrationStatus.CONNECTED
                )
                for _ in range(count)
            )
        )
    )


class TestConcurrentCallbacksQueueOneRun:
    async def test_callbacks_on_a_created_record_queue_one_learner_run(
        self, raw_collection: AsyncIOMotorCollection, connected_index, queue: MagicMock
    ) -> None:
        await raw_collection.insert_one(_record("created"))

        assert await _callbacks() == [True] * CALLBACKS

        assert queue.learner.await_count == 1
        assert queue.dispatch.await_count == 1
        assert len(await raw_collection.find({}).to_list(length=None)) == 1

    async def test_callbacks_with_no_record_at_all_queue_one_learner_run(
        self, raw_collection: AsyncIOMotorCollection, connected_index, queue: MagicMock
    ) -> None:
        assert await _callbacks() == [True] * CALLBACKS

        assert queue.learner.await_count == 1
        assert queue.dispatch.await_count == 1
        stored = await raw_collection.find({}).to_list(length=None)
        assert len(stored) == 1
        assert stored[0]["status"] == "connected"
        assert UserIntegrationDocument.model_validate(stored[0]).connected_at is not None

    async def test_a_burst_after_the_connect_queues_nothing(
        self, raw_collection: AsyncIOMotorCollection, connected_index, queue: MagicMock
    ) -> None:
        await raw_collection.insert_one(_record("connected"))

        assert await _callbacks() == [True] * CALLBACKS

        # A re-auth is a connect that says nothing new, so no learner pass and no event.
        queue.learner.assert_not_awaited()
        queue.dispatch.assert_not_awaited()
