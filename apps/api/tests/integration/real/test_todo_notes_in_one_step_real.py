"""A run files both of a todo's notes and the todo's own update in one step, against real Postgres + Redis.

The pgvector embeddings and the VFS projection are the patched seams.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools.coding.edit_tool import edit
from app.agents.tools.tracked_todo_tools import update_tracked_todo
from app.constants.todos import WaitingOn
from app.db.repositories.todos import todo_repository
from app.models.todo_models import TodoUpdate
from app.services.todo_canvas_storage import append_activity
from app.services.tracked_todo_service import TrackedTodoService

pytestmark = pytest.mark.service

_STARTED = "- 2026-12-24T03:00:00+00:00 [run_started] woken_by=schedule"
_MINE = "- 2026-12-24T03:00:20+00:00 [checked] Omar has not answered, nudge drafted"


@pytest.fixture(autouse=True)
def _offline_seams() -> Iterator[None]:
    with (
        patch("app.services.tracked_todo_service.update_canvas_embedding", new_callable=AsyncMock),
        patch("app.services.todo_canvas_storage._schedule_reindex"),
        patch("app.services.tracked_todo_service.schedule_gaia_tasks_sync"),
        patch("app.services.todo_canvas_storage.schedule_gaia_tasks_sync"),
    ):
        yield


@pytest.mark.regression
async def test_both_notes_and_the_todo_update_written_at_once_are_all_saved(user_id: str) -> None:
    """Regression: the update's own log lines made the entry beside it fail in 95% of email runs."""
    created = await TrackedTodoService.create_tracked_todo(
        user_id,
        "Omar about the venue",
        initial_canvas="## Current State\nWaiting on Omar.\n",
        schedule=TodoUpdate(
            waiting_on=WaitingOn.EVENT, scheduled_at=datetime.now(UTC) + timedelta(days=1)
        ),
    )
    todo_id = created.todo.id
    await append_activity(todo_id, user_id, _STARTED)
    folder = f"/workspace/gaia-tasks/{todo_id}"
    config: RunnableConfig = {"configurable": {"user_id": user_id, "thread_id": "t-1"}}

    results = await asyncio.gather(
        update_tracked_todo.ainvoke(
            {"todo_id": todo_id, "scheduled_at": "5d", "waiting_on": "event"}, config
        ),
        edit.ainvoke(
            {
                "path": f"{folder}/canvas.md",
                "old_string": "Waiting on Omar.",
                "new_string": "Waiting on Omar, nudge drafted.",
            },
            config,
        ),
        edit.ainvoke(
            {
                "path": f"{folder}/activity.md",
                "old_string": _STARTED,
                "new_string": f"{_STARTED}\n{_MINE}",
            },
            config,
        ),
    )

    assert not [result for result in results if "Error" in result]
    todo = await todo_repository.get(todo_id, user_id=user_id)
    assert todo is not None
    assert "nudge drafted" in (todo.canvas_content or "")
    entries = (todo.activity_content or "").splitlines()
    assert entries.count(_MINE) == 1
    assert entries.index(_STARTED) < entries.index(_MINE)
    assert [entry for entry in entries if "[scheduled]" in entry][-1] != entries[0]
