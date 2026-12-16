"""The /workspace/gaia-tasks/ sync reads a todo's note bodies only when it was written since.

The finders are contract-tested against real Postgres; this pins the glue that decides
which bodies to read, which is where the sync once re-read every tracked todo whole on
each write to one of them.
"""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.todos import GAIA_TRACKED_LABEL
from app.models.todo_models import Priority, TodoDocument, TrackedTodoHead
from app.services.gaia_tasks_fs import sync_user_gaia_tasks

pytestmark = pytest.mark.unit

MODULE = "app.services.gaia_tasks_fs"
USER_ID = "507f1f77bcf86cd799439011"
FIRST, SECOND = "66f838cc8829054e5f10e401", "66f838cc8829054e5f10e402"
CREATED = datetime(2026, 9, 1, tzinfo=UTC)
LATER = datetime(2026, 9, 2, tzinfo=UTC)


def _head(todo_id: str, updated_at: datetime = CREATED) -> TrackedTodoHead:
    return TrackedTodoHead(
        id=todo_id,
        title=f"Task {todo_id[-1]}",
        labels=[GAIA_TRACKED_LABEL],
        due_date=None,
        due_date_timezone=None,
        priority=Priority.NONE,
        project_id=None,
        completed=False,
        completed_at=None,
        scheduled_at=None,
        recurrence=None,
        expires_at=None,
        references=[],
        created_at=CREATED,
        updated_at=updated_at,
    )


def _doc(todo_id: str, canvas: str) -> TodoDocument:
    return TodoDocument(
        id=todo_id,
        user_id=USER_ID,
        title=f"Task {todo_id[-1]}",
        labels=[GAIA_TRACKED_LABEL],
        canvas_content=canvas,
        created_at=CREATED,
    )


class _Todos:
    """The two finders the sync reads, over a fixed set of rows."""

    def __init__(self) -> None:
        self.heads = [_head(FIRST), _head(SECOND)]
        self.canvases = {FIRST: "first v1", SECOND: "second v1"}
        self.list_tracked_heads_since = AsyncMock(side_effect=lambda *_a, **_k: self.heads)
        self.find_by_ids = AsyncMock(
            side_effect=lambda _user, ids: [_doc(i, self.canvases[i]) for i in ids]
        )

    def write(self, todo_id: str, canvas: str) -> None:
        self.canvases[todo_id] = canvas
        self.heads = [_head(h.id, LATER) if h.id == todo_id else h for h in self.heads]


@pytest.fixture
def todos(tmp_path: Path):
    repo = _Todos()
    with (
        patch(f"{MODULE}.todo_repository", repo),
        patch("app.services._vfs_scheduler._is_mounted", return_value=True),
        patch("app.services._vfs_scheduler.user_workspace_path", return_value=tmp_path),
        patch(f"{MODULE}.user_workspace_path", return_value=tmp_path),
    ):
        yield repo


def _canvas(root: Path, todo_id: str) -> str:
    (folder,) = (root / "gaia-tasks").glob(f"*-{todo_id[-8:]}")
    return (folder / "canvas.md").read_text()


async def test_the_first_sync_reads_every_body(todos: _Todos, tmp_path: Path) -> None:
    assert await sync_user_gaia_tasks(USER_ID) == 2

    todos.find_by_ids.assert_awaited_once_with(USER_ID, [FIRST, SECOND])
    assert _canvas(tmp_path, SECOND) == "second v1"


async def test_a_write_to_one_task_reads_only_that_tasks_bodies(
    todos: _Todos, tmp_path: Path
) -> None:
    await sync_user_gaia_tasks(USER_ID)
    todos.write(SECOND, "second v2")
    todos.find_by_ids.reset_mock()

    assert await sync_user_gaia_tasks(USER_ID) == 1

    todos.find_by_ids.assert_awaited_once_with(USER_ID, [SECOND])
    assert (_canvas(tmp_path, FIRST), _canvas(tmp_path, SECOND)) == ("first v1", "second v2")


async def test_an_unchanged_set_reads_no_bodies(todos: _Todos) -> None:
    await sync_user_gaia_tasks(USER_ID)
    todos.find_by_ids.reset_mock()

    assert await sync_user_gaia_tasks(USER_ID) == 0

    todos.find_by_ids.assert_not_awaited()
