"""A tracked todo whose resume fails stays paused, even when Postgres refuses any further write to its pause."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.constants.todos import GAIA_TRACKED_LABEL
from app.db.repositories.todos import todo_repository
from app.models.scheduler_models import DeactivationReason
from app.models.todo_models import TodoDocument, TodoUpdate
from app.services.tracked_todo_service import TrackedTodoService, tracked_todo_service
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

REASON = DeactivationReason.SUBSCRIPTION_LAPSED


async def _paused_todo(user_id: str) -> TodoDocument:
    created = await todo_repository.create(
        TodoDocument.model_validate(
            {
                "user_id": user_id,
                "title": "Watch the inbox",
                "labels": [GAIA_TRACKED_LABEL],
                "scheduled_at": datetime.now(UTC) - timedelta(hours=1),
            }
        )
    )
    await todo_repository.update(
        created.id, user_id=user_id, update=TodoUpdate(pause_reason=REASON)
    )
    return created


@pytest.mark.regression
async def test_a_resume_whose_rearm_fails_leaves_the_todo_paused_for_the_retry(
    make_user: MakeUser,
) -> None:
    user_id = await make_user(new_object_id())
    todo = await _paused_todo(user_id)
    real_update = todo_repository.update

    async def update_refusing_a_repause(
        doc_id: str, *, user_id: str, update: TodoUpdate
    ) -> TodoDocument | None:
        if update.pause_reason is not None:
            raise ConnectionError("postgres refused the compensating write")
        return await real_update(doc_id, user_id=user_id, update=update)

    with (
        patch.object(todo_repository, "update", update_refusing_a_repause),
        patch.object(
            TrackedTodoService,
            "schedule_execution",
            AsyncMock(side_effect=ConnectionError("redis")),
        ),
        pytest.raises(ExceptionGroup),
    ):
        await tracked_todo_service.resume_paused_for(user_id, REASON)

    assert [t.id for t in await todo_repository.find_paused_for_reason(user_id, REASON)] == [
        todo.id
    ]
