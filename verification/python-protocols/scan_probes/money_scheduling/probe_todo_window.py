"""Probe: an EXECUTE watch whose run could not be enqueued: does the next event still run?

Rule triggers.todo_window_released_on_failure. Real dispatch_to_subscribed_todos, real todo repository
(Postgres) and window/cooldown claims (Redis). One injected fault: enqueueing the first run fails once.
Run: copy into apps/api/tests/e2e/ and run under test-services.sh exec.
"""

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.models.todo_models import TodoDocument
from app.models.trigger_subscription_models import (
    SubscriptionAction,
    SubscriptionResolution,
    TriggerSubscription,
)
from app.models.user_models import UserDocument
from app.services.triggers.subscription_dispatch import dispatch_to_subscribed_todos
from shared.py.ids import new_object_id

pytestmark = pytest.mark.e2e
_MOD = "app.services.triggers.subscription_dispatch"
GMAIL = "gmail_new_message"


@pytest.fixture
async def user_id(pg_engine: AsyncEngine) -> AsyncIterator[str]:  # noqa: ARG001 -- requested so the schema exists first
    user = await user_repository.create(UserDocument(email=f"{new_object_id()}@example.com"))
    yield user.id
    await user_repository.delete(user.id)


@pytest.mark.usefixtures("real_redis")
async def test_failed_first_run_does_not_strand_the_next_event(user_id: str) -> None:
    todo = await todo_repository.create(
        TodoDocument.model_validate({"user_id": user_id, "title": "Watch replies"})
    )
    await todo_repository.add_trigger_subscription(
        todo.id,
        user_id=user_id,
        subscription=TriggerSubscription(
            trigger_name=GMAIL,
            conditions=[],
            action=SubscriptionAction.EXECUTE,
            resolution=SubscriptionResolution.ACCOUNT,
        ),
    )
    run_enqueues = AsyncMock(side_effect=[RuntimeError("queue blip"), None])
    drain_enqueues = AsyncMock(return_value=None)
    with (
        patch(f"{_MOD}.RedisPoolManager.get_pool", AsyncMock(return_value=None)),
        patch(f"{_MOD}.enqueue_worker_job", run_enqueues),
        patch(
            "app.services.triggers.batching.RedisPoolManager.get_pool", AsyncMock(return_value=None)
        ),
        patch("app.services.triggers.batching.enqueue_worker_job", drain_enqueues),
        patch(f"{_MOD}.capture"),
    ):
        try:
            first = await dispatch_to_subscribed_todos(GMAIL, None, user_id, {"thread_id": "t-1"})
        except RuntimeError as failed:
            first = f"raised {failed}"
        second = await dispatch_to_subscribed_todos(GMAIL, None, user_id, {"thread_id": "t-2"})
    print(
        f"\nevent 1 -> {first}; event 2 fired={second}; direct run enqueues={run_enqueues.await_count}; "
        f"drain jobs scheduled={drain_enqueues.await_count} "
        f"(defer {[c.kwargs.get('_defer_by') for c in drain_enqueues.await_args_list]})"
    )
    assert run_enqueues.await_count + drain_enqueues.await_count >= 2, "event 2 never reached a run"
