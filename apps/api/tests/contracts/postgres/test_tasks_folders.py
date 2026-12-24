"""The tasks a user has, as folders the agent reads with bash: written from real Postgres to a real disk."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.briefing import DAILY_BRIEFING_TASK_KEY
from app.constants.tasks import TaskAssignee, TaskDocumentKind
from app.models.agent_config import AgentConfigurableView
from app.models.task_models import TaskDocument, TaskExtras
from app.schemas.tasks import TaskCreateRequest, TaskUpdateRequest
from app.services.gaia_tasks_fs import sync_user_gaia_tasks
from app.services.question_service import ask_question
from app.services.storage.gaia_tasks_vfs import GaiaTaskMeta
from app.services.tasks import reading, talking, writing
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


async def test_meta_json_says_everything_the_tasks_own_page_does(
    rent: TaskDocument, disk: Path, pg_engine: AsyncEngine
) -> None:
    boiler = await make_task(
        ME,
        TaskCreateRequest.model_validate(
            {
                "title": "Fix the boiler",
                "body": "Ask the landlord first",
                "assignee": "gaia",
                "priority": "high",
                "parent_id": rent.id,
                "due": {"on": "2030-01-05", "time": "09:30"},
                "delivery": "silent",
                "triggers": [{"kind": "schedule", "cron": "0 9 * * *"}],
                "checklist": ["Find the lease"],
            }
        ),
        "Asia/Kolkata",
    )
    mum = await make_task(
        ME,
        TaskCreateRequest.model_validate(
            {"title": "Call mum", "is_reminder": True, "due": {"on": "2030-01-05", "time": "09:30"}}
        ),
        "Asia/Kolkata",
    )
    await writing.update_task(ME, mum.id, TaskUpdateRequest(is_done=True), "Asia/Kolkata")
    run = AgentConfigurableView(
        execution_mode="background",
        task_run_id="run",
        active_task_id=boiler.id,
        conversation_id=await talking.open_chat(ME, boiler.id),
        user_id=ME,
    )
    await ask_question(run, ME, "Which plumber?", about="the boiler")
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "UPDATE tasks SET waiting_on = 'time', waiting_for = 'the landlord',"
                " flags = '{needs_reply}' WHERE id = :id"
            ),
            {"id": boiler.id},
        )

    await sync_user_gaia_tasks(ME)

    for task in (boiler, mum):
        meta = json.loads((_folder(disk, task) / "meta.json").read_text())
        assert set(meta) == set(GaiaTaskMeta.__annotations__)
        page = (await reading.get_task(ME, task.id)).model_dump(mode="json", exclude_none=True)
        # To the minute, the way the user says it.
        assert meta.pop("due_time") == page["due_time"].removesuffix(":00") == "09:30"
        changed = datetime.fromisoformat(meta.pop("updated_at"))
        dates = {key: meta.pop(key) for key in ("created_at", "completed_at")}
        assert meta == {key: page.get(key) for key in meta}
        assert {key: at and datetime.fromisoformat(at) for key, at in dates.items()} == {
            key: datetime.fromisoformat(page[key]) if key in page else None for key in dates
        }
        assert changed >= task.updated_at
    assert page["state"] == "done"


async def test_a_note_written_later_is_when_the_task_last_changed(
    rent: TaskDocument, disk: Path, pg_engine: AsyncEngine
) -> None:
    noted = datetime(2030, 1, 5, 9, 30, tzinfo=UTC)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("UPDATE task_documents SET updated_at = :noted WHERE task_id = :id"),
            {"noted": noted, "id": rent.id},
        )

    await sync_user_gaia_tasks(ME)

    meta = json.loads((_folder(disk, rent) / "meta.json").read_text())
    assert datetime.fromisoformat(meta["updated_at"]) == noted


async def test_no_more_open_ones_are_shown_than_the_page_shows(
    rent: TaskDocument, disk: Path
) -> None:
    await _gaias("Plan the trip", "# Plan the trip")

    with patch("app.services.gaia_tasks_fs.TASK_OPEN_MAX", 1):
        assert await sync_user_gaia_tasks(ME) == 1


async def test_only_the_latest_finished_ones_are_kept_up_to_the_pages_own_limit(
    rent: TaskDocument, disk: Path
) -> None:
    later = await _gaias("Plan the trip", "# Plan the trip")
    for task in (rent, later):
        await writing.update_task(ME, task.id, TaskUpdateRequest(is_done=True), "UTC")

    with patch("app.services.gaia_tasks_fs.TASK_DONE_PAGE_SIZE", 1):
        await sync_user_gaia_tasks(ME)

    assert [folder.name[-8:] for folder in (disk / "gaia-tasks").glob("*-*")] == [later.id[-8:]]
