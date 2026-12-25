"""The files GAIA keeps about a task, read and written through the coding tools' paths on real Postgres."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.agents.tools.coding import edit_tool, read_tool, write_tool
from app.constants.tasks import TaskAssignee, TaskDocumentKind
from app.db.repositories.tasks import task_repository
from app.models.task_models import TaskDocument, TaskExtras
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest, TaskUpdateRequest
from app.services.gaia_task_files import (
    GaiaTaskPathError,
    NoteConflictError,
    RootFile,
    TaskFile,
    read_file,
    resolve,
    write_file,
)
from app.services.tasks import keeping_up, writing
from app.services.tasks.making import make_task
from app.services.tasks.notes import add_to_activity
from shared.py.wide_events import _spawned_tasks

ME = "6812f0b3c9a14e2b7d5a9b01"
SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9b02"
SAME_TAIL = ("aaaaaaaaaaaaaaaa7d5a9b99", "bbbbbbbbbbbbbbbb7d5a9b99")
CANVAS = (
    "# Fix the thing\n\n## Standing rules\n\n## Done when\n\n## Evidence\n\n## Key Details\nk\n\n"
    "## Current State\nopen\n\n## Context\n\n## Learnings\n"
)
PLAN = f"{CANVAS}\n## The plan\n1. Call the landlord\n"


@pytest.fixture
async def task(pg_engine: AsyncEngine, make_user: MakeUser) -> TaskDocument:
    await make_user(ME)
    await make_user(SOMEONE_ELSE)
    return await make_task(
        ME,
        TaskCreateRequest(title="Fix the thing", assignee=TaskAssignee.GAIA),
        "UTC",
        TaskExtras(notes={TaskDocumentKind.CANVAS: CANVAS}),
    )


async def _open(task: TaskDocument, name: str) -> TaskFile:
    ref = await resolve(f"gaia-tasks/fix-the-thing-{task.id[-8:]}/{name}", ME)
    assert isinstance(ref, TaskFile)
    return ref


async def _says(task: TaskDocument, name: str) -> str:
    return await read_file(await _open(task, name), ME)


async def test_a_folder_is_found_by_its_short_id_or_the_whole_id(task: TaskDocument) -> None:
    by_name = await _open(task, "canvas.md")
    by_id = await resolve(f"gaia-tasks/{task.id}/canvas.md", ME)
    assert by_name == by_id
    # The title in the folder's name is only for reading: a renamed task keeps its old path.
    renamed = await resolve(f"gaia-tasks/an-older-title-{task.id[-8:]}/canvas.md", ME)
    assert renamed == by_id


@pytest.mark.parametrize("folder", ["{id}", "fix-the-thing-{short}"])
async def test_someone_elses_task_is_not_there(task: TaskDocument, folder: str) -> None:
    path = folder.format(id=task.id, short=task.id[-8:])
    with pytest.raises(GaiaTaskPathError, match=r"no task (with id|matches)"):
        await resolve(f"gaia-tasks/{path}/canvas.md", SOMEONE_ELSE)


async def test_two_tasks_with_one_short_id_are_both_named(task: TaskDocument) -> None:
    for task_id in SAME_TAIL:
        await task_repository.create(
            TaskDocument(id=task_id, user_id=ME, title="Twin", assignee=TaskAssignee.GAIA)
        )
    with pytest.raises(GaiaTaskPathError) as refused:
        await resolve("gaia-tasks/twin-7d5a9b99/canvas.md", ME)
    assert str(refused.value) == (
        f"folder 'twin-7d5a9b99' matches 2 tasks ({', '.join(SAME_TAIL)}); "
        "use the full task id as the folder name instead"
    )


@pytest.mark.parametrize(
    "path",
    [
        "sessions/abc/scratch/x.md",
        "gaia-tasksish/x.md",
        "gaia-tasks/random.txt",
        "gaia-tasks/fix-the-thing-00000000/notes.md",
        "gaia-tasks/fix-the-thing-00000000/sub/canvas.md",
    ],
)
async def test_a_path_that_is_not_ours_falls_through_to_disk(task: TaskDocument, path: str) -> None:
    assert await resolve(path, ME) is None


async def test_a_path_under_a_session_is_pointed_at_the_real_one(task: TaskDocument) -> None:
    with pytest.raises(GaiaTaskPathError, match="use /workspace/gaia-tasks/x-00000000/canvas.md"):
        await resolve("sessions/c/scratch/gaia-tasks/x-00000000/canvas.md", ME)


async def test_files_nobody_wrote_read_as_empty(task: TaskDocument) -> None:
    assert await _says(task, "canvas.md") == CANVAS
    for name in ("activity.md", "log.md"):
        assert await _says(task, name) == ""


async def test_the_index_and_meta_show_the_task_as_it_stands(task: TaskDocument) -> None:
    index = await read_file(RootFile("index.md"), ME)
    assert f"`fix-the-thing-{task.id[-8:]}`" in index
    assert "fix-the-thing" not in await read_file(RootFile("index.md"), SOMEONE_ELSE)
    meta = await _says(task, "meta.json")
    assert '"title": "Fix the thing"' in meta
    assert '"assignee": "gaia"' in meta
    await writing.add_trigger(ME, task.id, ScheduleTriggerInput(cron="0 9 * * *"), "UTC")
    assert "0 9 * * *" in await _says(task, "meta.json")


async def test_a_document_the_task_is_about_is_edited_in_a_section_of_its_own(
    task: TaskDocument,
) -> None:
    assert await write_file(await _open(task, "canvas.md"), ME, PLAN) is None
    assert await _says(task, "canvas.md") == PLAN


async def test_a_canvas_missing_sections_gets_them(task: TaskDocument) -> None:
    without = CANVAS.replace("## Done when\n\n", "")
    assert await write_file(await _open(task, "canvas.md"), ME, without) is None
    assert await _says(task, "canvas.md") == CANVAS


@pytest.mark.parametrize(
    ("section", "body"),
    [
        ("Standing rules", CANVAS.replace("rules\n", "rules\n- reply in French\n")),
        ("Key Details", CANVAS.replace("\nk\n", "\nk2\n")),
        ("Current State", CANVAS.replace("\nopen\n", "\ndone\n")),
        ("Current State", CANVAS.replace("## Current State\nopen\n\n", "")),
        (
            "Key Details, Current State",
            CANVAS.replace("\nk\n", "\nk2\n").replace("\nopen\n", "\ndone\n"),
        ),
        ("Learnings", f"{CANVAS}\nask earlier\n"),
    ],
    ids=["a rule", "a detail", "the state", "the state dropped", "two of them", "a lesson"],
)
async def test_what_a_record_keeps_cannot_be_changed_in_the_file(
    task: TaskDocument, section: str, body: str
) -> None:
    refused = await write_file(await _open(task, "canvas.md"), ME, body)
    assert refused is not None
    assert f"not saved: {section} cannot be changed" in refused
    assert "finish_task's record" in refused
    assert await _says(task, "canvas.md") == CANVAS


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (f"{PLAN}\n## The plan\nagain\n", 'merge the 2 "## The plan" sections'),
        (f"{CANVAS}\n## Activity Log (append)\n- ran\n", '"## Activity Log (append)"'),
        (CANVAS.replace("## Context\n", "## Context\n### 2026-09-26 research\n"), "dated"),
    ],
    ids=["a section twice", "a log", "a dated entry"],
)
async def test_a_canvas_out_of_shape_is_refused_and_nothing_is_lost(
    task: TaskDocument, body: str, problem: str
) -> None:
    refused = await write_file(await _open(task, "canvas.md"), ME, body)
    assert refused is not None
    assert problem in refused
    assert refused.endswith(
        "The canvas keeps one section each for Standing rules, Done when, Evidence, Key Details, "
        "Current State, Context, Learnings (plus any of your own)."
    )
    assert await _says(task, "canvas.md") == CANVAS


async def test_what_gaia_writes_down_is_searched_and_shown_at_once(task: TaskDocument) -> None:
    with (
        patch.object(keeping_up, "index_task", AsyncMock()) as indexed,
        patch.object(keeping_up.websocket_manager, "announce", AsyncMock()) as announced,
    ):
        await add_to_activity(ME, task.id, "- triaged 10 threads\n")
        await add_to_activity(ME, task.id, "- result sent")
        assert await write_file(await _open(task, "canvas.md"), ME, PLAN) is None
        await asyncio.gather(*_spawned_tasks)
    assert (await _open(task, "activity.md")).body == "- triaged 10 threads\n- result sent"
    assert [call.args for call in indexed.await_args_list] == [(ME, task.id)] * 3
    assert {call.args[0] for call in announced.await_args_list} == {ME}
    assert announced.await_count == 3


@pytest.mark.parametrize("name", ["activity.md", "log.md", "meta.json"])
async def test_what_gaia_writes_itself_cannot_be_edited(task: TaskDocument, name: str) -> None:
    refused = await write_file(await _open(task, name), ME, "x")
    assert refused is not None
    assert name in refused
    index = await write_file(RootFile("index.md"), ME, "x")
    assert index is not None
    assert "generated" in index


async def test_the_second_of_two_writers_is_told_to_read_again(task: TaskDocument) -> None:
    first, second = await _open(task, "canvas.md"), await _open(task, "canvas.md")
    assert await write_file(first, ME, PLAN) is None
    with pytest.raises(NoteConflictError):
        await write_file(second, ME, PLAN.replace("Call", "Write to"))
    assert await _says(task, "canvas.md") == PLAN


async def test_two_who_both_found_no_canvas_do_not_both_write_it(task: TaskDocument) -> None:
    bare = await task_repository.create(
        TaskDocument(id=SAME_TAIL[0], user_id=ME, title="Bare", assignee=TaskAssignee.GAIA)
    )
    path = f"gaia-tasks/{bare.id}/canvas.md"
    first, second = await resolve(path, ME), await resolve(path, ME)
    assert first is not None and second is not None
    mine = "# Bare\n\n## The plan\nmine\n"
    assert await write_file(first, ME, mine) is None
    with pytest.raises(NoteConflictError):
        await write_file(second, ME, mine.replace("mine", "yours"))


async def test_notes_about_a_deleted_task_say_it_is_gone(task: TaskDocument) -> None:
    ref = await _open(task, "canvas.md")
    await writing.delete_task(ME, task.id)
    refused = await write_file(ref, ME, PLAN)
    assert refused == f"Error: the task {task.id} no longer exists."


async def test_the_file_tools_read_write_and_edit_a_canvas_without_a_sandbox(
    task: TaskDocument,
) -> None:
    """The notes live in the database, so an agent with no sandbox at all still works on them."""
    config = RunnableConfig(
        configurable={"user_id": ME}, metadata={"user_id": ME, "conversation_id": "conv-1"}
    )
    folder = f"/workspace/gaia-tasks/fix-the-thing-{task.id[-8:]}"
    path = f"{folder}/canvas.md"
    with (
        patch.object(read_tool, "acquire_sandbox", side_effect=AssertionError("no sandbox")),
        patch.object(write_tool, "acquire_sandbox", side_effect=AssertionError("no sandbox")),
        patch.object(edit_tool, "acquire_sandbox", side_effect=AssertionError("no sandbox")),
    ):
        written = await write_tool.write.ainvoke({"path": path, "content": PLAN}, config)
        assert not written.startswith("Error")
        edit = {"path": path, "old_string": "Call the", "new_string": "Write to the"}
        await edit_tool.edit.ainvoke(edit, config)
        assert "Write to the landlord" in await read_tool.read.ainvoke({"path": path}, config)
        for nowhere in (f"{folder}/plans.md", f"{folder}/activity.md"):
            refused = await write_tool.write.ainvoke({"path": nowhere, "content": "x"}, config)
            assert refused.startswith("Error:") and "cannot be written" in refused


@pytest.mark.parametrize("name", ["canvas.md", "activity.md"])
async def test_a_file_about_the_users_own_task_points_to_where_its_note_is(
    task: TaskDocument, name: str
) -> None:
    own = await make_task(ME, TaskCreateRequest(title="Thesis defence"), "UTC")
    with pytest.raises(GaiaTaskPathError, match="keeps its note in its details"):
        await resolve(f"gaia-tasks/{own.id}/{name}", ME)
    assert await resolve(f"gaia-tasks/{own.id}/meta.json", ME) is not None


async def test_what_gaia_wrote_on_a_task_it_handed_over_can_be_read_and_not_changed(
    task: TaskDocument,
) -> None:
    await writing.update_task(ME, task.id, TaskUpdateRequest(assignee=TaskAssignee.USER), "UTC")
    ref = await _open(task, "canvas.md")
    assert await read_file(ref, ME) == CANVAS
    refused = await write_file(ref, ME, PLAN)
    assert refused is not None and "keeps its note in its details" in refused
    assert await read_file(await _open(task, "canvas.md"), ME) == CANVAS
