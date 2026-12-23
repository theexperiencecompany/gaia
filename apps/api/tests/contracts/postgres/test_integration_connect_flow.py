"""A connect reaches the learner's queue once, seen from the service down.

The repository's own contract proves one conditional write decides the transition, and the
service's unit tests prove it publishes only that transition. Only running them together
against Postgres shows that callbacks landing at once queue one run, which is the property
the learner's "exactly one first run" rests on.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.constants.integrations import IntegrationStatus
from app.db.repositories.user_integrations import user_integration_repository
from app.models.integration_models import UserIntegrationDocument
from app.services.integrations import user_integration_status
from app.services.integrations.user_integration_status import update_user_integration_status
from app.utils.redis_utils import RedisPoolManager
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

INTEGRATION_ID = "gmail"
CALLBACKS = 8


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Record what reaches the two queues a connect feeds, without an ARQ pool to feed them to."""
    learner = AsyncMock()
    dispatch = AsyncMock()
    monkeypatch.setattr("app.services.tasks.app_learner_hooks.enqueue_worker_job", learner)
    monkeypatch.setattr("app.services.integrations.integration_events.enqueue_worker_job", dispatch)
    # The ARQ pool is a process-wide singleton: one an earlier test opened on its own event
    # loop fails here, and the connect hooks swallow that, so neither queue would be reached.
    monkeypatch.setattr(RedisPoolManager, "get_pool", AsyncMock())
    monkeypatch.setattr(user_integration_status, "schedule_user_integrations_sync", MagicMock())
    monkeypatch.setattr(user_integration_status, "announce_integration_changed", AsyncMock())
    monkeypatch.setattr(user_integration_status, "report_wait_met", AsyncMock())
    return MagicMock(learner=learner, dispatch=dispatch)


async def _owner(make_user: MakeUser, status: IntegrationStatus | None) -> str:
    user_id = await make_user(new_object_id())
    if status is not None:
        await user_integration_repository.create(
            UserIntegrationDocument(user_id=user_id, integration_id=INTEGRATION_ID, status=status)
        )
    return user_id


async def _callbacks(user_id: str) -> list[bool]:
    return list(
        await asyncio.gather(
            *(
                update_user_integration_status(user_id, INTEGRATION_ID, IntegrationStatus.CONNECTED)
                for _ in range(CALLBACKS)
            )
        )
    )


class TestConcurrentCallbacksQueueOneRun:
    async def test_callbacks_on_a_created_record_queue_one_learner_run(
        self, make_user: MakeUser, queue: MagicMock
    ) -> None:
        user_id = await _owner(make_user, IntegrationStatus.CREATED)

        assert await _callbacks(user_id) == [True] * CALLBACKS

        assert queue.learner.await_count == 1
        assert queue.dispatch.await_count == 1
        assert len(await user_integration_repository.list_for_user(user_id)) == 1

    async def test_callbacks_with_no_record_at_all_queue_one_learner_run(
        self, make_user: MakeUser, queue: MagicMock
    ) -> None:
        user_id = await _owner(make_user, None)

        assert await _callbacks(user_id) == [True] * CALLBACKS

        assert queue.learner.await_count == 1
        assert queue.dispatch.await_count == 1
        [stored] = await user_integration_repository.list_for_user(user_id)
        assert stored.status == IntegrationStatus.CONNECTED
        assert stored.connected_at is not None

    async def test_a_burst_after_the_connect_queues_nothing(
        self, make_user: MakeUser, queue: MagicMock
    ) -> None:
        user_id = await _owner(make_user, IntegrationStatus.CONNECTED)

        assert await _callbacks(user_id) == [True] * CALLBACKS

        # A re-auth is a connect that says nothing new, so no learner pass and no event.
        queue.learner.assert_not_awaited()
        queue.dispatch.assert_not_awaited()
