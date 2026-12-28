"""The /workspace/gaia-tasks/ sync reads a todo's note bodies only when it was written since.

The finders are contract-tested against real Postgres; this pins the glue that decides
which bodies to read, which is where the sync once re-read every tracked todo whole on
each write to one of them.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.todos import GAIA_TRACKED_LABEL
from app.models.todo_models import Priority, TodoDocument, TrackedTodoHead
from app.services.gaia_tasks_fs import (
    ACTIVE_WINDOW_DAYS,
    fetch_active_projections,
    gaia_task_meta,
    load_stale_bodies,
    sync_user_gaia_tasks,
)
from app.services.storage.workspace_path import WorkspacePath
from tests.helpers import present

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
        patch(
            "app.services._vfs_scheduler.user_workspace_path", return_value=WorkspacePath(tmp_path)
        ),
        patch(f"{MODULE}.user_workspace_path", return_value=WorkspacePath(tmp_path)),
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


async def test_the_index_rows_come_from_the_users_heads_inside_the_window(todos: _Todos) -> None:
    before = datetime.now(UTC)

    projections = await fetch_active_projections(USER_ID)

    ((user,), window) = present(todos.list_tracked_heads_since.await_args)
    cutoff = window["completed_since"]
    assert user == USER_ID
    assert (
        before - timedelta(days=ACTIVE_WINDOW_DAYS)
        <= cutoff
        <= before - timedelta(days=ACTIVE_WINDOW_DAYS - 1)
    )
    assert projections[0] == {
        "id": FIRST,
        "meta": gaia_task_meta(todos.heads[0]),
        "bodies": None,
    }


async def test_staleness_is_read_from_the_users_own_workspace(tmp_path: Path) -> None:
    repo = _Todos()
    with (
        patch(f"{MODULE}.todo_repository", repo),
        patch(f"{MODULE}.user_workspace_path", return_value=WorkspacePath(tmp_path)) as workspace,
    ):
        await load_stale_bodies(USER_ID, await fetch_active_projections(USER_ID))

    workspace.assert_called_once_with(USER_ID)


def test_the_meta_carries_every_field_the_agent_reads() -> None:
    due = datetime(2026, 10, 1, tzinfo=UTC)
    head = _head(FIRST).model_copy(
        update={
            "completed": True,
            "completed_at": LATER,
            "priority": Priority.HIGH,
            "due_date": due,
            "due_date_timezone": "Asia/Kolkata",
            "references": [SECOND],
            "scheduled_at": due,
            "recurrence": "FREQ=DAILY",
            "expires_at": due,
            "project_id": "p1",
        }
    )

    assert gaia_task_meta(head) == {
        "title": "Task 1",
        "completed": True,
        "completed_at": LATER,
        "priority": "high",
        "due_date": due,
        "due_date_timezone": "Asia/Kolkata",
        "labels": [GAIA_TRACKED_LABEL],
        "references": [SECOND],
        "scheduled_at": due,
        "recurrence": "FREQ=DAILY",
        "expires_at": due,
        "project_id": "p1",
        "created_at": CREATED,
        "updated_at": CREATED,
    }
