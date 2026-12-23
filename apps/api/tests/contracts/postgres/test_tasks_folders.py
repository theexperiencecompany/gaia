"""The tasks a user has, as folders the agent reads with bash: written from real Postgres to a real disk."""

from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.briefing import DAILY_BRIEFING_TASK_KEY
from app.constants.tasks import TaskAssignee, TaskDocumentKind
from app.models.task_models import TaskDocument, TaskExtras
from app.schemas.tasks import TaskCreateRequest, TaskUpdateRequest
from app.services.gaia_tasks_fs import sync_user_gaia_tasks
from app.services.tasks import reading, writing
from app.services.tasks.making import make_task

ME = "6812f0b3c9a14e2b7d5a9b01"


@pytest.fixture
def disk(tmp_path: Path) -> Iterator[Path]:
    """Return the user's workspace, mounted."""
    with (
        patch("app.services._vfs_scheduler._is_mounted", return_value=True),
        patch("app.services._vfs_scheduler.user_workspace_path", return_value=tmp_path),
        patch("app.services.gaia_tasks_fs.user_workspace_path", return_value=tmp_path),
        # Each test asks for its own sync; the one every write schedules would race it.
        patch("app.services.tasks.keeping_up.schedule_gaia_tasks_sync"),
    ):
        yield tmp_path


@pytest.fixture
async def rent(pg_engine: AsyncEngine, make_user: MakeUser) -> TaskDocument:
    await make_user(ME)
    return await _gaias("Chase the rent", "# Chase the rent\nowed since May")


async def _gaias(title: str, canvas: str) -> TaskDocument:
    return await make_task(
        ME,
        TaskCreateRequest(title=title, assignee=TaskAssignee.GAIA),
        "UTC",
        TaskExtras(notes={TaskDocumentKind.CANVAS: canvas}),
    )


def _folder(disk: Path, task: TaskDocument) -> Path:
    (folder,) = (disk / "gaia-tasks").glob(f"*-{task.id[-8:]}")
    return folder


async def test_each_task_is_a_folder_with_its_notes_and_the_users_own_too(
    rent: TaskDocument, disk: Path
) -> None:
    milk = await make_task(ME, TaskCreateRequest(title="Buy milk", checklist=["Oat"]), "UTC")
    assert await sync_user_gaia_tasks(ME) == 2
    assert _folder(disk, rent).name.startswith("chase-the-rent-")
    assert "owed since May" in (_folder(disk, rent) / "canvas.md").read_text()
    meta = json.loads((_folder(disk, milk) / "meta.json").read_text())
    assert (meta["assignee"], meta["state"]) == ("user", "open")
    assert [line["title"] for line in meta["checklist"]] == ["Oat"]
    index = (disk / "gaia-tasks" / "index.md").read_text()
    assert "Buy milk" in index
    assert "Chase the rent" in index


async def test_only_a_changed_task_is_written_again(rent: TaskDocument, disk: Path) -> None:
    other = await _gaias("Plan the trip", "# Plan the trip")
    await sync_user_gaia_tasks(ME)
    assert await sync_user_gaia_tasks(ME) == 0
    await writing.update_task(ME, other.id, TaskUpdateRequest(title="Plan the Goa trip"), "UTC")
    assert await sync_user_gaia_tasks(ME) == 1
    # The folder is named after the task, so the old name goes with the new one's arrival.
    assert _folder(disk, other).name.startswith("plan-the-goa-trip-")


async def test_a_deleted_task_leaves_no_folder(rent: TaskDocument, disk: Path) -> None:
    await sync_user_gaia_tasks(ME)
    await writing.delete_task(ME, rent.id)
    await sync_user_gaia_tasks(ME)
    assert list((disk / "gaia-tasks").glob(f"*-{rent.id[-8:]}")) == []


async def test_a_task_finished_long_ago_loses_its_folder_but_a_recent_one_keeps_it(
    rent: TaskDocument, disk: Path, pg_engine: AsyncEngine
) -> None:
    old = await _gaias("Old work", "# Old work")
    for task in (rent, old):
        await writing.update_task(ME, task.id, TaskUpdateRequest(is_done=True), "UTC")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET completed_at = now() - interval '31 days' WHERE id = :id"),
            {"id": old.id},
        )
    await sync_user_gaia_tasks(ME)
    assert _folder(disk, rent).is_dir()
    assert list((disk / "gaia-tasks").glob(f"*-{old.id[-8:]}")) == []


async def test_the_old_todos_folder_is_taken_away(rent: TaskDocument, disk: Path) -> None:
    (disk / "todos" / "buy-milk-00000000").mkdir(parents=True)
    await sync_user_gaia_tasks(ME)
    assert not (disk / "todos").exists()


async def test_the_briefs_are_not_shown_as_tasks(rent: TaskDocument, disk: Path) -> None:
    await make_task(
        ME,
        TaskCreateRequest(title="Daily brief", assignee=TaskAssignee.GAIA),
        "UTC",
        TaskExtras(system_key=DAILY_BRIEFING_TASK_KEY),
    )
    await sync_user_gaia_tasks(ME)
    assert "Daily brief" not in (disk / "gaia-tasks" / "index.md").read_text()
    shown = await reading.list_tasks(ME, "UTC")
    assert [task.title for task in shown.tasks] == ["Chase the rent"]
