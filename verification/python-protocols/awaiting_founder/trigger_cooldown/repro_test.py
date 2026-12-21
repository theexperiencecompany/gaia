"""Repro: a NOTIFY watch whose action failed keeps its cooldown, dropping the next event.

The next matching event inside the window is dropped although nothing reached the user.

Real dispatch_to_subscribed_todos, real todo_repository (Postgres), real cooldown SET NX (Redis).
The one injected fault: notification_service.notify raises once (any transient failure there).
Run: copy into apps/api/tests/e2e/ and `mise test:one:services` it (real Postgres + Redis).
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
async def user_id(
    pg_engine: AsyncEngine,  # noqa: ARG001 -- requested for the migrated database it sets up
) -> AsyncIterator[str]:
    user = await user_repository.create(UserDocument(email=f"{new_object_id()}@example.com"))
    yield user.id
    await user_repository.delete(user.id)


@pytest.mark.usefixtures("real_redis")
async def test_failed_notify_keeps_cooldown_and_drops_next_event(user_id: str) -> None:
    todo = await todo_repository.create(
        TodoDocument.model_validate({"user_id": user_id, "title": "Watch replies"})
    )
    await todo_repository.add_trigger_subscription(
        todo.id,
        user_id=user_id,
        subscription=TriggerSubscription(
            trigger_name=GMAIL,
            conditions=[],
            action=SubscriptionAction.NOTIFY,
            resolution=SubscriptionResolution.ACCOUNT,
        ),  # default cooldown_seconds (900)
    )
    notify = AsyncMock(side_effect=[RuntimeError("notification store blip"), None])
    with patch(f"{_MOD}.notification_service.notify", notify), patch(f"{_MOD}.capture"):
        first = await dispatch_to_subscribed_todos(GMAIL, None, user_id, {"thread_id": "t-1"})
        second = await dispatch_to_subscribed_todos(GMAIL, None, user_id, {"thread_id": "t-2"})
    print(
        f"\nevent 1 fired={first} (notify raised); event 2 fired={second}; notify calls={notify.await_count}"
    )
    assert notify.await_count == 2, "event 2 was dropped by a cooldown no delivered action earned"
