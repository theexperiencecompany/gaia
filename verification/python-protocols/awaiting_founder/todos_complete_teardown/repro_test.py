"""Repro: a tracked todo whose completion died after it was marked done keeps its watches for good.

Runs the REAL TrackedTodoService.complete_tracked_todo against real Postgres through the contract
suite's pg_engine/make_user fixtures. The only fault is one failed watch clear (a DB blip or a
deploy between the completion write and the teardown), then the caller retries as its job does.
Run: copy into apps/api/tests/contracts/postgres/ and `mise test:one:services` it.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.constants.todos import GAIA_TRACKED_LABEL, TodoCompleter
from app.db.repositories.todos import todo_repository
from app.models.todo_models import TodoDocument
from app.models.trigger_subscription_models import (
    SubscriptionAction,
    SubscriptionResolution,
    TriggerSubscription,
)
from app.services.tracked_todo_service import tracked_todo_service
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")


async def test_a_retried_completion_tears_down_the_watches_the_first_one_missed(
    make_user: MakeUser,
) -> None:
    user_id = await make_user(new_object_id())
    watch = TriggerSubscription.model_validate(
        {
            "trigger_name": "gmail_new_message",
            "action": SubscriptionAction.EXECUTE,
            "resolution": SubscriptionResolution.ACCOUNT,
        }
    )
    todo = await todo_repository.create(
        TodoDocument.model_validate(
            {
                "user_id": user_id,
                "title": "Wait for the invoice",
                "labels": [GAIA_TRACKED_LABEL],
                "trigger_subscriptions": [watch],
            }
        )
    )
    real_clear = todo_repository.clear_trigger_subscriptions
    attempts: list[int] = []

    async def clear_failing_once(todo_id: str, *, user_id: str) -> TodoDocument | None:
        attempts.append(1)
        if len(attempts) == 1:
            raise ConnectionError("postgres went away between the completion write and the clear")
        return await real_clear(todo_id, user_id=user_id)

    with patch.object(todo_repository, "clear_trigger_subscriptions", clear_failing_once):
        with pytest.raises(ConnectionError):
            await tracked_todo_service.complete_tracked_todo(
                todo.id, user_id, summary="done", by=TodoCompleter.USER
            )
        retried = await tracked_todo_service.complete_tracked_todo(
            todo.id, user_id, summary="done", by=TodoCompleter.USER
        )

    stored = await todo_repository.get(todo.id, user_id=user_id)
    assert retried is True
    assert stored is not None and stored.completed
    print(
        f"clear attempts: {len(attempts)}; watches left on the completed todo: {len(stored.trigger_subscriptions)}"
    )
    assert stored.trigger_subscriptions == []
