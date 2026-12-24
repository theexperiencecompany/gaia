"""A scout follows its integration: one learn queued per connect, dropped only once it stays disconnected."""

from unittest.mock import AsyncMock, sentinel

import pytest
from tests.factories import make_user_id
from tests.helpers import present

from app.constants import scouts as scout_constants
from app.constants.scouts import LEARN_SCOUT_TASK
from app.db.repositories.scouts import scouts_repository
from app.db.repositories.signal_memory import signal_memory_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.services.briefing.scouts import lifecycle
from app.services.briefing.scouts.lifecycle import forget_integration, queue_scout_learn
from app.services.integrations.hooks import IntegrationConnection
from app.utils.redis_utils import RedisPoolManager

USER_ID = make_user_id()


async def test_a_connect_queues_one_learn_per_user_and_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    enqueue = AsyncMock()
    monkeypatch.setattr(RedisPoolManager, "get_pool", AsyncMock(return_value=sentinel.pool))
    monkeypatch.setattr(lifecycle, "enqueue_worker_job", enqueue)

    await queue_scout_learn(
        IntegrationConnection(
            user_id=USER_ID,
            integration_id="linear",
            account=None,
            newly_connected=True,
            reconnected=False,
            primary_live=True,
        )
    )

    enqueue.assert_awaited_once_with(
        sentinel.pool,
        LEARN_SCOUT_TASK,
        USER_ID,
        "linear",
        _job_id=f"{LEARN_SCOUT_TASK}:{USER_ID}:linear",
    )


@pytest.mark.regression
async def test_a_disconnect_keeps_the_scout_and_queues_its_forget_past_a_grace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: reconnecting an app wiped its scout and memory, so old rows led as news."""
    drop_scout, drop_memory = AsyncMock(), AsyncMock()
    enqueue = AsyncMock()
    monkeypatch.setattr(scouts_repository, "delete_for", drop_scout)
    monkeypatch.setattr(signal_memory_repository, "delete_for_integration", drop_memory)
    monkeypatch.setattr(RedisPoolManager, "get_pool", AsyncMock(return_value=sentinel.pool))
    monkeypatch.setattr(lifecycle, "enqueue_worker_job", enqueue)

    await present(lifecycle.SCOUT_INTEGRATION_HOOKS.on_disconnected)(USER_ID, "linear")

    drop_scout.assert_not_awaited()
    drop_memory.assert_not_awaited()
    enqueue.assert_awaited_once_with(
        sentinel.pool,
        scout_constants.FORGET_SCOUT_TASK,
        USER_ID,
        "linear",
        _job_id=f"{scout_constants.FORGET_SCOUT_TASK}:{USER_ID}:linear",
        _defer_by=scout_constants.SCOUT_FORGET_GRACE,
    )


@pytest.mark.parametrize(("connected", "dropped"), [(False, True), (True, False)])
async def test_the_forget_drops_the_scout_and_memory_only_while_still_disconnected(
    monkeypatch: pytest.MonkeyPatch, connected: bool, dropped: bool
) -> None:
    drop_scout, drop_memory = AsyncMock(return_value=1), AsyncMock(return_value=3)
    monkeypatch.setattr(scouts_repository, "delete_for", drop_scout)
    monkeypatch.setattr(signal_memory_repository, "delete_for_integration", drop_memory)
    monkeypatch.setattr(
        user_integration_repository,
        "is_connected",
        AsyncMock(
            side_effect=lambda user_id, app: connected and (user_id, app) == (USER_ID, "linear")
        ),
    )

    assert await forget_integration(USER_ID, "linear") is dropped

    expected = [((USER_ID, "linear"),)] if dropped else []
    assert drop_scout.await_args_list == drop_memory.await_args_list == expected
