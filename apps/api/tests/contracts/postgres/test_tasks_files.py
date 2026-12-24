"""The files GAIA keeps about a task, read and written through the coding tools' paths on real Postgres."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.agents.tools.coding import edit_tool, read_tool, write_tool
from app.constants.task_work import OBSERVATIONS_MAX_CHARS, STANDING_RULES_MAX_CHARS
from app.constants.tasks import TaskAssignee, TaskDocumentKind
from app.db.repositories.tasks import task_repository
from app.models.task_models import TaskDocument, TaskExtras
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest, TaskUpdateRequest
from app.services.gaia_task_files import (
    STANDING_RULES_NOT_YOURS,
    GaiaTaskPathError,
    NoteConflictError,
    NoteWriter,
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
STARTED = "- 2026-10-01T08:00:03+00:00 [run_started] scheduled run"
FINISHED = "- 2026-10-01T08:04:10+00:00 [run_finished] result sent"
MINE = "- 2026-10-01T08:04:12+00:00 [run] triaged 10 threads"
CHAT = NoteWriter(user_id=ME, background=False)
RUN = NoteWriter(user_id=ME, background=True)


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
    for name in ("activity.md", "observations.md", "log.md"):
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


async def test_a_canvas_missing_sections_gets_them(task: TaskDocument) -> None:
    refused = await write_file(
        await _open(task, "canvas.md"), CHAT, "# New\n\n## Key Details\nmine\n"
    )
    assert refused is None
    saved = await _says(task, "canvas.md")
    assert "## Key Details\nmine" in saved
    for section in ("Standing rules", "Done when", "Current State", "Learnings"):
        assert saved.count(f"## {section}") == 1


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (f"{CANVAS}\n## Learnings\nagain\n", 'merge the 2 "## Learnings" sections'),
        (f"{CANVAS}\n## Activity Log (append)\n- ran\n", '"## Activity Log (append)"'),
        (f"{CANVAS}\n### 2026-09-26 research\n- found\n", "dated"),
        (
            CANVAS.replace(
                "## Standing rules\n",
                f"## Standing rules\n{'r' * (STANDING_RULES_MAX_CHARS + 1)}\n",
            ),
            'shorten "## Standing rules"',
        ),
    ],
    ids=["a section twice", "a log", "a dated entry", "rules too long"],
)
async def test_a_canvas_out_of_shape_is_refused_and_nothing_is_lost(
    task: TaskDocument, body: str, problem: str
) -> None:
    refused = await write_file(await _open(task, "canvas.md"), CHAT, body)
    assert refused is not None
    assert problem in refused
    assert await _says(task, "canvas.md") == CANVAS


async def test_only_the_users_own_turn_may_change_a_standing_rule(task: TaskDocument) -> None:
    ruled = CANVAS.replace("## Standing rules\n", "## Standing rules\n- reply in English\n")
    refused = await write_file(await _open(task, "canvas.md"), RUN, ruled)
    assert refused == STANDING_RULES_NOT_YOURS
    assert await write_file(await _open(task, "canvas.md"), CHAT, ruled) is None
    moved = ruled.replace("## Current State\nopen", "## Current State\nretried")
    assert await write_file(await _open(task, "canvas.md"), RUN, moved) is None
    assert await _says(task, "canvas.md") == moved


@pytest.mark.parametrize(
    "rewrite",
    [MINE, STARTED.replace("scheduled", "manual"), f"{STARTED}, then abandoned"],
    ids=["dropped", "edited", "run on"],
)
async def test_the_activity_log_never_loses_an_entry(task: TaskDocument, rewrite: str) -> None:
    await add_to_activity(ME, task.id, STARTED)
    refused = await write_file(await _open(task, "activity.md"), RUN, rewrite)
    assert refused is not None
    assert "append-only" in refused
    assert await _says(task, "activity.md") == STARTED


async def test_what_gaia_writes_down_is_searched_and_shown_at_once(task: TaskDocument) -> None:
    with (
        patch.object(keeping_up, "index_task", AsyncMock()) as indexed,
        patch.object(keeping_up.websocket_manager, "announce", AsyncMock()) as announced,
    ):
        await add_to_activity(ME, task.id, f"{MINE}\n")
        await add_to_activity(ME, task.id, FINISHED)
        assert await write_file(await _open(task, "canvas.md"), CHAT, CANVAS) is None
        await asyncio.gather(*_spawned_tasks)
    assert (await _open(task, "activity.md")).body == f"{MINE}\n{FINISHED}"
    assert [call.args for call in indexed.await_args_list] == [(ME, task.id)] * 3
    assert {call.args[0] for call in announced.await_args_list} == {ME}
    assert announced.await_count == 3


async def test_an_entry_copied_back_into_the_log_is_not_added_again(task: TaskDocument) -> None:
    for entry in (STARTED, FINISHED):
        await add_to_activity(ME, task.id, entry)
    log = f"{STARTED}\n{FINISHED}"
    copied = f"{log}\n{STARTED}\n{FINISHED}\n{MINE}\n{MINE}"
    assert await write_file(await _open(task, "activity.md"), RUN, copied) is None
    assert await _says(task, "activity.md") == f"{log}\n{MINE}"
    # A line with no time of its own may be true of two days.
    undated = f"{log}\n{MINE}\n### 2026-10-01\n- nothing new\n### 2026-10-02\n- nothing new"
    assert await write_file(await _open(task, "activity.md"), RUN, undated) is None
    assert await _says(task, "activity.md") == undated


async def test_an_entry_added_above_one_logged_meanwhile_goes_last(task: TaskDocument) -> None:
    """Regression: GAIA logged a line beside the edit, so 95% of email runs had their entry refused."""
    for entry in (STARTED, FINISHED):
        await add_to_activity(ME, task.id, entry)
    above = f"{STARTED}\n{MINE}\n  for the signed quote\n{FINISHED}"
    assert await write_file(await _open(task, "activity.md"), RUN, above) is None
    assert await _says(task, "activity.md") == (
        f"{STARTED}\n{FINISHED}\n{MINE}\n  for the signed quote"
    )


async def test_a_log_that_ends_in_an_empty_line_takes_an_entry_all_the_same(
    task: TaskDocument,
) -> None:
    await add_to_activity(ME, task.id, f"{STARTED}\n")
    log = f"{STARTED}\n{FINISHED}"
    assert await write_file(await _open(task, "activity.md"), RUN, log) is None
    assert await _says(task, "activity.md") == log


async def test_observations_are_held_to_their_size(task: TaskDocument) -> None:
    whole = "o" * OBSERVATIONS_MAX_CHARS
    refused = await write_file(await _open(task, "observations.md"), RUN, whole + "o")
    assert refused is not None
    assert f"{OBSERVATIONS_MAX_CHARS + 1} characters" in refused
    assert await write_file(await _open(task, "observations.md"), RUN, whole) is None
    assert await _says(task, "observations.md") == whole


@pytest.mark.parametrize("name", ["log.md", "meta.json"])
async def test_what_gaia_writes_itself_cannot_be_edited(task: TaskDocument, name: str) -> None:
    refused = await write_file(await _open(task, name), CHAT, "x")
    assert refused is not None
    assert name in refused
    index = await write_file(RootFile("index.md"), CHAT, "x")
    assert index is not None
    assert "generated" in index


async def test_the_second_of_two_writers_is_told_to_read_again(task: TaskDocument) -> None:
    first, second = await _open(task, "canvas.md"), await _open(task, "canvas.md")
    mine = CANVAS.replace("open", "waiting for Priya")
    assert await write_file(first, RUN, mine) is None
    with pytest.raises(NoteConflictError, match=task.id):
        await write_file(second, RUN, CANVAS.replace("open", "done"))
    assert await _says(task, "canvas.md") == mine


async def test_two_who_both_found_no_file_do_not_both_write_it(task: TaskDocument) -> None:
    first, second = await _open(task, "activity.md"), await _open(task, "activity.md")
    assert await write_file(first, RUN, STARTED) is None
    with pytest.raises(NoteConflictError):
        await write_file(second, RUN, MINE)
    assert await _says(task, "activity.md") == STARTED


async def test_notes_about_a_deleted_task_say_it_is_gone(task: TaskDocument) -> None:
    ref = await _open(task, "canvas.md")
    await writing.delete_task(ME, task.id)
    refused = await write_file(ref, RUN, CANVAS.replace("open", "done"))
    assert refused == f"Error: the task {task.id} no longer exists."


async def test_the_file_tools_read_write_and_edit_a_tasks_notes_without_a_sandbox(
    task: TaskDocument,
) -> None:
    """The notes live in the database, so an agent with no sandbox at all still works on them."""
    config = RunnableConfig(
        configurable={"user_id": ME}, metadata={"user_id": ME, "conversation_id": "conv-1"}
    )
    folder = f"/workspace/gaia-tasks/fix-the-thing-{task.id[-8:]}"
    path = f"{folder}/activity.md"
    with (
        patch.object(read_tool, "acquire_sandbox", side_effect=AssertionError("no sandbox")),
        patch.object(write_tool, "acquire_sandbox", side_effect=AssertionError("no sandbox")),
        patch.object(edit_tool, "acquire_sandbox", side_effect=AssertionError("no sandbox")),
    ):
        entry = "- 2026-12-01T09:00:00+00:00 called the landlord\n"
        assert "Error" not in await write_tool.write.ainvoke(
            {"path": path, "content": entry}, config
        )
        edit = {"path": path, "old_string": "landlord\n", "new_string": "landlord, he agreed\n"}
        await edit_tool.edit.ainvoke(edit, config)
        assert "called the landlord" in await read_tool.read.ainvoke({"path": path}, config)
        nowhere = f"{folder}/plans.md"
        refused = await write_tool.write.ainvoke({"path": nowhere, "content": "x"}, config)
        assert refused.startswith("Error:") and "not an editable notes file" in refused


@pytest.mark.parametrize("name", ["canvas.md", "activity.md", "observations.md"])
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
    refused = await write_file(ref, CHAT, CANVAS.replace("open", "done"))
    assert refused is not None and "keeps its note in its details" in refused
    assert await read_file(await _open(task, "canvas.md"), ME) == CANVAS
