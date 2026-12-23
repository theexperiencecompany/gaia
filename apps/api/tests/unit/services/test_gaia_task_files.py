"""Unit tests for gaia_task_files, the /workspace/gaia-tasks/ path router.

The coding tools use it so canvas.md / activity.md live on the todo doc, not on disk.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants import todos as todo_constants
from app.constants.todos import GAIA_TRACKED_LABEL
from app.models.todo_models import Priority, TodoDocument
from app.services import gaia_task_files
from app.services.gaia_task_files import (
    GaiaTaskFile,
    GaiaTaskPathError,
    NoteConflictError,
    RootFile,
    TaskFile,
    read_file,
    resolve,
    write_file,
)
from app.services.gaia_tasks_fs import gaia_task_meta, task_bodies
from shared.py.ids import is_object_id
from tests.factories import closed_when_completed
from tests.helpers import last_await

_MOD = "app.services.gaia_task_files"
USER_ID = "507f1f77bcf86cd799439011"
TODO_ID = "66f838cc8829054e5f10e407"
SHORT = TODO_ID[-8:]
FOLDER = f"fix-the-thing-{SHORT}"


RUN_STARTED = "- 2026-10-01T08:00:03+00:00 [run_started] scheduled run (conversation ab12cd34)"
RUN_FINISHED = "- 2026-10-01T08:04:10+00:00 [run_finished] result sent on telegram"

VALID_CANVAS = (
    "# Fix the thing\n\n## Standing rules\n\n## Done when\n\n## Evidence\n\n## Key Details\nk\n\n## Current State\nopen\n\n"
    "## Context\n\n## Learnings\n"
)
OBSERVATIONS = (
    "# Observations\n\n## Senders\n### notifications@github.com\n"
    "- conclusion: GitHub notifications — low priority\n- confidence: medium\n"
)


def _writer(*, background: bool = False) -> gaia_task_files.NoteWriter:
    """Name the writer: the user's own chat turn, or with background=True a run with nobody in it."""
    return gaia_task_files.NoteWriter(user_id=USER_ID, background=background)


def _doc(**overrides: object) -> TodoDocument:
    data: dict[str, object] = {
        "id": TODO_ID,
        "user_id": USER_ID,
        "title": "Fix the thing",
        "labels": [GAIA_TRACKED_LABEL],
        "canvas_content": "# Fix the thing\n\n## Key Details\nk\n",
        "activity_content": "- 2026-09-01T09:00:00+00:00 started",
        "log_content": "## created",
        "created_at": datetime(2026, 9, 1, tzinfo=UTC),
        "updated_at": datetime(2026, 9, 2, tzinfo=UTC),
    }
    data.update(overrides)
    return TodoDocument.model_validate(closed_when_completed(data))


@pytest.fixture
def mock_repo():
    """Patch the repository singleton at both import seams (this module and the projection glue)."""
    with (
        patch(f"{_MOD}.todo_repository") as m,
        patch("app.services.gaia_tasks_fs.todo_repository", m),
    ):
        m.get = AsyncMock(return_value=None)
        m.find_tracked_by_short_id = AsyncMock(return_value=[])
        m.is_valid_id = is_object_id
        yield m


class TestResolve:
    async def test_non_gaia_tasks_path_is_none(self, mock_repo):
        assert await resolve("sessions/abc/scratch/x.md", USER_ID) is None
        assert await resolve("gaia-tasksish/x.md", USER_ID) is None

    async def test_root_index(self, mock_repo):
        assert await resolve("gaia-tasks/index.md", USER_ID) == RootFile(name="index.md")

    async def test_root_unknown_file_falls_through(self, mock_repo):
        assert await resolve("gaia-tasks/random.txt", USER_ID) is None

    async def test_folder_by_short_id(self, mock_repo):
        doc = _doc()
        mock_repo.find_tracked_by_short_id.return_value = [doc]

        ref = await resolve(f"gaia-tasks/{FOLDER}/canvas.md", USER_ID)

        assert ref == TaskFile(todo=doc, filename=GaiaTaskFile.CANVAS)
        mock_repo.find_tracked_by_short_id.assert_awaited_once_with(USER_ID, short_id=SHORT)

    async def test_folder_by_full_object_id(self, mock_repo):
        doc = _doc()
        mock_repo.get.return_value = doc

        ref = await resolve(f"gaia-tasks/{TODO_ID}/activity.md", USER_ID)

        assert ref == TaskFile(todo=doc, filename=GaiaTaskFile.ACTIVITY)
        mock_repo.find_tracked_by_short_id.assert_not_awaited()
        # The full id is looked up for THIS user — a dropped/swapped folder or
        # user_id silently reads another user's todo.
        mock_repo.get.assert_awaited_once_with(TODO_ID, user_id=USER_ID)

    async def test_full_id_of_a_non_tracked_todo_is_an_error(self, mock_repo):
        mock_repo.get.return_value = _doc(labels=["work"])

        with pytest.raises(GaiaTaskPathError, match="not a tracked todo"):
            await resolve(f"gaia-tasks/{TODO_ID}/canvas.md", USER_ID)

    async def test_a_full_id_that_exists_for_no_one_names_the_id(self, mock_repo):
        # A well-formed ObjectId the repo cannot find (wrong user or deleted) is
        # its own error, distinct from "not a tracked todo" and from the
        # short-id no-match — the message must carry the id that was tried.
        with pytest.raises(GaiaTaskPathError, match=f"no tracked todo with id {TODO_ID}"):
            await resolve(f"gaia-tasks/{TODO_ID}/canvas.md", USER_ID)

    async def test_unknown_folder_is_an_error(self, mock_repo):
        with pytest.raises(GaiaTaskPathError) as exc:
            await resolve(f"gaia-tasks/{FOLDER}/canvas.md", USER_ID)

        message = str(exc.value)
        assert "no tracked todo" in message
        # The recovery hint must survive verbatim — an uppercased or mangled
        # copy of it still "contains" nothing useful to the model.
        assert "/ or read its index.md for the current folder names" in message

    async def test_ambiguous_short_id_is_an_error(self, mock_repo):
        second_id = "a" * 16 + SHORT
        mock_repo.find_tracked_by_short_id.return_value = [_doc(), _doc(id=second_id)]

        with pytest.raises(GaiaTaskPathError) as exc:
            await resolve(f"gaia-tasks/{FOLDER}/canvas.md", USER_ID)

        message = str(exc.value)
        assert "matches 2" in message
        # Every colliding id is listed so the caller can pick one; the recovery
        # hint is verbatim.
        assert f"({TODO_ID}, {second_id})" in message
        assert "; use the full todo id as the folder name instead" in message

    async def test_unknown_filename_in_task_folder_falls_through(self, mock_repo):
        mock_repo.find_tracked_by_short_id.return_value = [_doc()]

        assert await resolve(f"gaia-tasks/{FOLDER}/notes.md", USER_ID) is None

    async def test_gaia_tasks_under_a_session_dir_names_the_absolute_path(self, mock_repo):
        """A relative gaia-tasks/... path under a session dir still names the absolute path in the error."""
        with pytest.raises(GaiaTaskPathError, match="/workspace/gaia-tasks/"):
            await resolve(f"sessions/conv-1/scratch/gaia-tasks/{FOLDER}/canvas.md", USER_ID)

    async def test_gaia_tasks_as_the_second_segment_rebuilds_the_full_tail(self, mock_repo):
        # `gaia-tasks` can appear at any depth, including index 1 — the detector
        # must scan the whole remainder, not skip the first element, and the
        # suggestion must join the real tail back onto /workspace/.
        with pytest.raises(GaiaTaskPathError) as exc:
            await resolve(f"sessions/gaia-tasks/{FOLDER}/canvas.md", USER_ID)

        message = str(exc.value)
        assert "use /workspace/gaia-tasks/" in message
        assert f"gaia-tasks/{FOLDER}/canvas.md" in message

    async def test_nested_path_falls_through(self, mock_repo):
        assert await resolve(f"gaia-tasks/{FOLDER}/sub/canvas.md", USER_ID) is None


class TestReadFile:
    async def test_canvas_activity_log(self, mock_repo):
        doc = _doc()

        assert await read_file(TaskFile(doc, GaiaTaskFile.CANVAS), USER_ID) == doc.canvas_content
        assert (
            await read_file(TaskFile(doc, GaiaTaskFile.ACTIVITY), USER_ID) == doc.activity_content
        )
        assert await read_file(TaskFile(doc, GaiaTaskFile.LOG), USER_ID) == doc.log_content

    async def test_unset_bodies_read_as_empty(self, mock_repo):
        doc = _doc(canvas_content=None, activity_content=None, log_content=None)

        assert await read_file(TaskFile(doc, GaiaTaskFile.CANVAS), USER_ID) == ""
        assert await read_file(TaskFile(doc, GaiaTaskFile.ACTIVITY), USER_ID) == ""
        assert await read_file(TaskFile(doc, GaiaTaskFile.OBSERVATIONS), USER_ID) == ""
        assert await read_file(TaskFile(doc, GaiaTaskFile.LOG), USER_ID) == ""

    async def test_observations_md_resolves_and_reads_its_own_body(
        self, mock_repo: MagicMock
    ) -> None:
        doc = _doc(observations_content=OBSERVATIONS)
        mock_repo.find_tracked_by_short_id = AsyncMock(return_value=[doc])

        ref = await resolve(f"gaia-tasks/{FOLDER}/observations.md", USER_ID)

        assert ref == TaskFile(doc, GaiaTaskFile.OBSERVATIONS)
        assert await read_file(ref, USER_ID) == OBSERVATIONS

    async def test_meta_json_matches_the_disk_projection(self, mock_repo):
        body = await read_file(TaskFile(_doc(), GaiaTaskFile.META), USER_ID)

        assert '"title": "Fix the thing"' in body
        assert '"completed": false' in body

    async def test_index_lists_the_active_set(self, mock_repo):
        doc = _doc()
        projections = [{"id": doc.id, "meta": gaia_task_meta(doc), "bodies": None}]
        with patch(
            f"{_MOD}.fetch_active_projections",
            new_callable=AsyncMock,
            return_value=projections,
        ) as fetch:
            body = await read_file(RootFile("index.md"), USER_ID)

        # The index is the user's own catalog — the lookup must be scoped to
        # the caller, not an unfiltered/None query.
        fetch.assert_awaited_once_with(USER_ID)
        assert f"`{FOLDER}`" in body
        assert "Fix the thing" in body


class TestWriteFile:
    @pytest.fixture
    def writers(self):
        with (
            patch(f"{_MOD}.write_canvas", new_callable=AsyncMock, return_value=True) as canvas,
            patch(f"{_MOD}.write_activity", new_callable=AsyncMock, return_value=True) as activity,
            patch(f"{_MOD}.tracked_todo_service.system_log", new_callable=AsyncMock) as syslog,
        ):
            yield canvas, activity, syslog

    async def test_canvas_write_goes_to_the_repository_and_audits(self, writers):
        canvas, activity, syslog = writers
        doc = _doc()

        result = await write_file(TaskFile(doc, GaiaTaskFile.CANVAS), _writer(), VALID_CANVAS)

        assert result is None
        canvas.assert_awaited_once_with(
            TODO_ID, USER_ID, VALID_CANVAS, expected_updated_at=doc.updated_at
        )
        activity.assert_not_awaited()
        # The audit line names this todo and this user, and records the file and
        # character count verbatim.
        syslog.assert_awaited_once_with(
            todo_id=TODO_ID,
            user_id=USER_ID,
            event_type="CANVAS_UPDATED",
            details=f"Agent wrote canvas.md ({len(VALID_CANVAS)} chars)",
        )

    async def test_a_canvas_missing_template_sections_gets_them_added(self, writers):
        canvas, _activity, _syslog = writers

        await write_file(
            TaskFile(_doc(), GaiaTaskFile.CANVAS),
            _writer(),
            "# new\n\n## Key Details\nk\n",
        )

        written = canvas.await_args.args[2]
        assert written.startswith(
            "# new\n\n## Standing rules\n\n## Done when\n\n## Evidence\n\n## Key Details\nk"
        )
        for section in ("## Current State", "## Context", "## Learnings"):
            assert written.count(section) == 1

    @pytest.mark.parametrize(
        ("body", "problem"),
        [
            (VALID_CANVAS + "\n## Learnings\nagain\n", 'merge the 2 "## Learnings" sections'),
            (VALID_CANVAS + "\n## Activity Log (append)\n- ran\n", '"## Activity Log (append)"'),
            (VALID_CANVAS + "\n### 2026-09-26 research\n- found\n", "dated"),
        ],
        ids=["repeated-section", "activity-section", "dated-entry"],
    )
    async def test_a_canvas_carrying_a_log_or_a_repeat_is_refused(self, writers, body, problem):
        canvas, _activity, syslog = writers

        refusal = await write_file(TaskFile(_doc(), GaiaTaskFile.CANVAS), _writer(), body)

        assert refusal is not None and problem in refusal
        canvas.assert_not_awaited()
        syslog.assert_not_awaited()

    @pytest.mark.regression
    async def test_a_background_run_cannot_write_a_standing_rule_of_its_own(self, writers):
        """Regression: a run's own "don't create parallel pending requests" later revoked a fresh approval."""
        canvas, _activity, syslog = writers
        body = VALID_CANVAS.replace(
            "## Standing rules\n", "## Standing rules\n- 2026-12-01: no parallel pending requests\n"
        )

        refusal = await write_file(
            TaskFile(_doc(canvas_content=VALID_CANVAS), GaiaTaskFile.CANVAS),
            _writer(background=True),
            body,
        )

        assert refusal == gaia_task_files.STANDING_RULES_NOT_YOURS
        canvas.assert_not_awaited()
        syslog.assert_not_awaited()

    async def test_a_background_run_may_rewrite_the_rest_of_the_canvas(self, writers):
        """The stored rule is kept word for word, so only the Current State moved."""
        canvas, _activity, _syslog = writers
        stored = VALID_CANVAS.replace(
            "## Standing rules\n", "## Standing rules\n- 2026-11-30: reply in English\n"
        )
        body = stored.replace("## Current State\n", "## Current State\n- retried\n")
        doc = _doc(canvas_content=stored)

        refusal = await write_file(
            TaskFile(doc, GaiaTaskFile.CANVAS), _writer(background=True), body
        )

        assert refusal is None
        canvas.assert_awaited_once_with(TODO_ID, USER_ID, body, expected_updated_at=doc.updated_at)

    async def test_a_chat_turn_records_the_users_rule(self, writers):
        canvas, _activity, _syslog = writers
        body = VALID_CANVAS.replace(
            "## Standing rules\n", "## Standing rules\n- 2026-12-01: keep retrying\n"
        )

        refusal = await write_file(
            TaskFile(_doc(canvas_content=VALID_CANVAS), GaiaTaskFile.CANVAS),
            _writer(),
            body,
        )

        assert refusal is None
        canvas.assert_awaited_once()

    async def test_a_canvas_with_standing_rules_past_their_cap_is_refused(self, writers):
        canvas, _activity, syslog = writers
        rules = "r" * (todo_constants.STANDING_RULES_MAX_CHARS + 1)
        body = VALID_CANVAS.replace("## Standing rules\n", f"## Standing rules\n{rules}\n")

        refusal = await write_file(TaskFile(_doc(), GaiaTaskFile.CANVAS), _writer(), body)

        assert refusal is not None and 'shorten "## Standing rules"' in refusal
        canvas.assert_not_awaited()
        syslog.assert_not_awaited()

    async def test_a_canvas_refusal_says_every_problem_and_the_shape_to_keep(self, writers):
        body = VALID_CANVAS + "\n## Learnings\nagain\n\n### 2026-09-26 research\n- found\n"

        refusal = await write_file(TaskFile(_doc(), GaiaTaskFile.CANVAS), _writer(), body)

        assert refusal == (
            'Error: canvas.md was not saved: merge the 2 "## Learnings" sections into one; '
            'move the dated "### YYYY-MM-DD" entries into activity.md. The canvas keeps one '
            "section each for Standing rules, Done when, Evidence, Key Details, Current State, Context, Learnings (plus any of "
            "your own); dated entries and run logs belong in activity.md."
        )

    async def test_an_activity_refusal_says_how_to_append(self, writers):
        refusal = await write_file(TaskFile(_doc(), GaiaTaskFile.ACTIVITY), _writer(), "- replaced")

        assert refusal == (
            "Error: activity.md is append-only. Keep every existing entry exactly as it is and "
            "add yours at the end; read the file again, since entries may have been added "
            "since you last read it."
        )

    async def test_an_append_after_a_stored_trailing_newline_is_accepted(self, writers):
        _canvas, activity, _syslog = writers
        doc = _doc(activity_content="- 2026-09-01T09:00:00+00:00 started\n")
        appended = "- 2026-09-01T09:00:00+00:00 started\n- 2026-09-02T10:00:00+00:00 replied"

        assert await write_file(TaskFile(doc, GaiaTaskFile.ACTIVITY), _writer(), appended) is None
        activity.assert_awaited_once()

    async def test_an_append_to_a_log_that_opens_on_a_blank_line_keeps_it(
        self, writers: tuple[AsyncMock, AsyncMock, AsyncMock]
    ) -> None:
        # Only the trailing edge of the stored log is normalized away, so the append
        # cannot swallow the blank line a todo's first entry sits under.
        _canvas, activity, _syslog = writers
        doc = _doc(activity_content="\n- 2026-09-01T09:00:00+00:00 started\n")
        appended = "\n- 2026-09-01T09:00:00+00:00 started\n- 2026-09-02T10:00:00+00:00 replied"

        assert await write_file(TaskFile(doc, GaiaTaskFile.ACTIVITY), _writer(), appended) is None
        activity.assert_awaited_once_with(
            TODO_ID, USER_ID, appended, expected_updated_at=doc.updated_at
        )

    async def test_activity_write_goes_to_the_repository(self, writers):
        canvas, activity, syslog = writers
        doc = _doc()
        appended = f"{doc.activity_content}\n- 2026-09-02T10:00:00+00:00 replied"

        assert await write_file(TaskFile(doc, GaiaTaskFile.ACTIVITY), _writer(), appended) is None
        activity.assert_awaited_once_with(
            TODO_ID, USER_ID, appended, expected_updated_at=doc.updated_at
        )
        canvas.assert_not_awaited()
        assert "activity.md" in syslog.await_args.kwargs["details"]

    async def test_the_first_entry_of_an_empty_activity_is_accepted(self, writers):
        _canvas, activity, _syslog = writers
        doc = _doc(activity_content=None)
        first = "- 2026-09-02T10:00:00+00:00 started"

        assert await write_file(TaskFile(doc, GaiaTaskFile.ACTIVITY), _writer(), first) is None
        activity.assert_awaited_once_with(
            TODO_ID, USER_ID, first, expected_updated_at=doc.updated_at
        )

    @pytest.mark.regression
    async def test_an_entry_already_in_the_log_is_not_appended_again(
        self, writers: tuple[AsyncMock, AsyncMock, AsyncMock]
    ) -> None:
        """Regression: desk runs copied GAIA's own run lines back into their appends, 2-4 times each."""
        _canvas, activity, _syslog = writers
        doc = _doc(activity_content=f"{RUN_STARTED}\n{RUN_FINISHED}")
        mine = "- 2026-10-01T08:04:12+00:00 [run] triaged 10 threads"

        await write_file(
            TaskFile(doc, GaiaTaskFile.ACTIVITY),
            _writer(),
            f"{RUN_STARTED}\n{RUN_FINISHED}\n{RUN_STARTED}\n{RUN_FINISHED}\n{mine}",
        )

        assert last_await(activity).args[2] == f"{RUN_STARTED}\n{RUN_FINISHED}\n{mine}"

    @pytest.mark.regression
    async def test_an_append_of_nothing_but_repeats_writes_nothing(
        self, writers: tuple[AsyncMock, AsyncMock, AsyncMock]
    ) -> None:
        _canvas, activity, syslog = writers
        doc = _doc(activity_content=f"{RUN_STARTED}\n{RUN_FINISHED}")

        result = await write_file(
            TaskFile(doc, GaiaTaskFile.ACTIVITY),
            _writer(),
            f"{doc.activity_content}\n{RUN_FINISHED}",
        )

        assert result is None
        activity.assert_not_awaited()
        syslog.assert_not_awaited()

    @pytest.mark.regression
    async def test_a_new_entry_repeated_within_one_append_is_written_once(
        self, writers: tuple[AsyncMock, AsyncMock, AsyncMock]
    ) -> None:
        _canvas, activity, _syslog = writers
        doc = _doc(activity_content=RUN_STARTED)
        mine = "- 2026-10-01T08:04:12+00:00 [run] triaged 10 threads"

        await write_file(
            TaskFile(doc, GaiaTaskFile.ACTIVITY),
            _writer(),
            f"{RUN_STARTED}\n{mine}\n{mine}",
        )

        assert last_await(activity).args[2] == f"{RUN_STARTED}\n{mine}"

    @pytest.mark.regression
    async def test_an_entry_added_above_ones_logged_meanwhile_goes_last(
        self, writers: tuple[AsyncMock, AsyncMock, AsyncMock]
    ) -> None:
        """Regression: GAIA logged a schedule change beside the edit, so 95% of email runs had it refused."""
        _canvas, activity, _syslog = writers
        rescheduled = "- 2026-10-01T08:04:10+00:00 [scheduled] run_at=2026-10-04 by=gaia"
        doc = _doc(activity_content=f"{RUN_STARTED}\n{rescheduled}\n")
        mine = "- 2026-10-01T08:04:12+00:00 [checked] still waiting\n  for the signed quote"

        refusal = await write_file(
            TaskFile(doc, GaiaTaskFile.ACTIVITY),
            _writer(),
            f"{RUN_STARTED}\n{mine}\n{rescheduled}\n",
        )

        assert refusal is None
        assert last_await(activity).args[2] == f"{RUN_STARTED}\n{rescheduled}\n{mine}\n"

    async def test_an_undated_line_may_repeat(
        self, writers: tuple[AsyncMock, AsyncMock, AsyncMock]
    ) -> None:
        """Only a timestamped entry is one record; "- nothing new" on two days is two entries."""
        _canvas, activity, _syslog = writers
        doc = _doc(activity_content="### 2026-09-30\n- nothing new")
        appended = f"{doc.activity_content}\n### 2026-10-01\n- nothing new"

        await write_file(TaskFile(doc, GaiaTaskFile.ACTIVITY), _writer(), appended)

        assert last_await(activity).args[2] == appended

    @pytest.mark.parametrize(
        "rewrite",
        [
            "- 2026-09-02T10:00:00+00:00 replied",
            "- 2026-09-01T09:00:00+00:00 begun\n- more",
            "- 2026-09-01T09:00:00+00:00 started, then abandoned",
        ],
        ids=["dropped-entry", "edited-entry", "extended-last-entry"],
    )
    async def test_activity_that_loses_an_earlier_entry_is_refused(self, writers, rewrite):
        """A read-then-write that missed an entry code appended in between used to erase it."""
        _canvas, activity, _syslog = writers

        refusal = await write_file(TaskFile(_doc(), GaiaTaskFile.ACTIVITY), _writer(), rewrite)

        assert refusal is not None and "append-only" in refusal
        activity.assert_not_awaited()

    async def test_observations_are_saved_whole_to_their_own_field(
        self, writers: tuple[AsyncMock, AsyncMock, AsyncMock]
    ) -> None:
        canvas, activity, syslog = writers
        doc = _doc()
        with patch(
            f"{_MOD}.write_observations", new_callable=AsyncMock, return_value=True
        ) as observations:
            result = await write_file(
                TaskFile(doc, GaiaTaskFile.OBSERVATIONS),
                _writer(),
                OBSERVATIONS,
            )

        assert result is None
        observations.assert_awaited_once_with(
            TODO_ID, USER_ID, OBSERVATIONS, expected_updated_at=doc.updated_at
        )
        canvas.assert_not_awaited()
        activity.assert_not_awaited()
        assert last_await(syslog).kwargs["details"] == (
            f"Agent wrote observations.md ({len(OBSERVATIONS)} chars)"
        )

    async def test_observations_past_their_cap_are_refused_unwritten(
        self, writers: tuple[AsyncMock, AsyncMock, AsyncMock]
    ) -> None:
        from app.constants.todos import OBSERVATIONS_MAX_CHARS

        body = "o" * (OBSERVATIONS_MAX_CHARS + 1)
        with patch(f"{_MOD}.write_observations", new_callable=AsyncMock) as observations:
            refusal = await write_file(TaskFile(_doc(), GaiaTaskFile.OBSERVATIONS), _writer(), body)
            at_cap = await write_file(
                TaskFile(_doc(), GaiaTaskFile.OBSERVATIONS),
                _writer(),
                body[:-1],
            )

        assert refusal == (
            f"Error: observations.md was not saved: {OBSERVATIONS_MAX_CHARS + 1} characters, "
            f"over its {OBSERVATIONS_MAX_CHARS}. Fold the oldest daily counts into earlier and "
            "drop the entries seen least recently."
        )
        assert at_cap is None
        observations.assert_awaited_once()

    @pytest.mark.parametrize("filename", [GaiaTaskFile.LOG, GaiaTaskFile.META])
    async def test_system_files_are_refused(self, writers, filename):
        canvas, activity, syslog = writers

        refusal = await write_file(TaskFile(_doc(), filename), _writer(), "x")

        assert refusal is not None
        assert filename.value in refusal
        assert (
            "Only canvas.md, activity.md, observations.md are editable under gaia-tasks/."
            in refusal
        )
        canvas.assert_not_awaited()
        activity.assert_not_awaited()
        syslog.assert_not_awaited()

    async def test_root_index_is_refused(self, writers):
        refusal = await write_file(RootFile("index.md"), _writer(), "x")

        assert refusal is not None and "generated" in refusal

    async def test_vanished_todo_is_an_error(self, writers, mock_repo):
        canvas, _, syslog = writers
        canvas.return_value = False
        mock_repo.get.return_value = None

        refusal = await write_file(TaskFile(_doc(), GaiaTaskFile.CANVAS), _writer(), VALID_CANVAS)

        assert refusal is not None and "no longer exists" in refusal
        # The re-read must look up THIS todo for THIS user to tell deletion
        # apart from a lost revision race.
        mock_repo.get.assert_awaited_once_with(TODO_ID, user_id=USER_ID)
        syslog.assert_not_awaited()

    async def test_concurrent_write_raises_for_retry(self, writers, mock_repo):
        canvas, _, syslog = writers
        canvas.return_value = False
        mock_repo.get.return_value = _doc()

        with pytest.raises(NoteConflictError) as exc:
            await write_file(TaskFile(_doc(), GaiaTaskFile.CANVAS), _writer(), VALID_CANVAS)

        # The conflict carries the todo id so a re-appliable caller knows what
        # to re-resolve.
        assert exc.value.args == (TODO_ID,)
        syslog.assert_not_awaited()

    async def test_audit_failure_still_succeeds(self, writers):
        canvas, _, syslog = writers
        syslog.side_effect = RuntimeError("audit down")

        with patch(f"{_MOD}.log") as mock_log:
            result = await write_file(
                TaskFile(_doc(), GaiaTaskFile.CANVAS), _writer(), VALID_CANVAS
            )

        assert result is None
        canvas.assert_awaited_once()
        # A failed audit is logged with the real event and all context — a
        # dropped keyword or a mangled message loses the only breadcrumb.
        mock_log.warning.assert_called_once_with(
            "gaia task audit log failed",
            error_type="RuntimeError",
            todo_id=TODO_ID,
            user_id=USER_ID,
            exc_info=True,
        )


class TestProjectGaiaTask:
    """gaia_task_meta and task_bodies shape the on-disk projection.

    Every field the agent reads must map across exactly.
    """

    def test_maps_notes_and_meta(self):
        doc = _doc(
            id="628b49d96dcde97a430dd4f5",
            title="Ship it",
            canvas_content="# c",
            activity_content="- a",
            observations_content="## o",
            log_content="## l",
            labels=[GAIA_TRACKED_LABEL],
            priority=Priority.HIGH,
            completed=True,
        )

        meta, bodies = gaia_task_meta(doc), task_bodies(doc)

        assert bodies == {"canvas": "# c", "activity": "- a", "observations": "## o", "log": "## l"}
        assert meta["title"] == "Ship it"
        assert meta["completed"] is True
        assert meta["priority"] == "high"
        assert meta["labels"] == [GAIA_TRACKED_LABEL]

    def test_unset_bodies_read_as_empty_strings(self):
        bodies = task_bodies(_doc(canvas_content=None, activity_content=None))

        assert bodies["canvas"] == ""
        assert bodies["activity"] == ""
        assert bodies["observations"] == ""
