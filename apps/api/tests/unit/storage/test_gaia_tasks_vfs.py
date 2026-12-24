"""Gaia-tasks VFS projection: staleness, naming, hash gating.

The database is the truth; /workspace/gaia-tasks/ is a derived copy the agent
reads as if it were the truth. Two failure classes matter and neither shows up
in a log line: a projection that outlives its database row (the agent acts on
a task the user deleted) and a projection that writes outside the tree it owns
(one user's data landing in another's, or a sibling projection getting wiped).

tmp_path is the real mount root — every path, mode bit and rmtree here is
genuine filesystem behavior. Nothing is mocked except one deliberate mid-write
failure injection; these functions take a Path and touch no network or DB.
"""

from __future__ import annotations

from datetime import UTC, datetime
import os
from pathlib import Path

import pytest

from app.services.storage import gaia_tasks_vfs as gtv
from app.services.storage._vfs_common import remove_tree, write_readonly_body
from app.services.storage.gaia_tasks_vfs import (
    GaiaTaskProjection,
    gaia_tasks_marker_path,
    materialize_gaia_tasks,
    per_doc_signature,
    read_gaia_tasks_marker,
    write_gaia_tasks_marker,
)

GUIDE = "# How to use gaia-tasks\n"

# Real ObjectId hex. The first 8 chars are the 4-byte creation *timestamp*, so
# ids minted in different seconds differ there and ids minted in the same second
# do not — both cases are exercised below.
ID_A = "6a70ad010000000000000001"
ID_B = "6a70ad020000000000000002"
SAME_SECOND_A = "6a70ad554e0de79bddbe0001"
SAME_SECOND_B = "6a70ad554e0de79bddbe0002"
MADE = datetime(2026, 1, 1, tzinfo=UTC)
LATER = datetime(2026, 2, 1, tzinfo=UTC)


def task(
    doc_id: str,
    title: str = "Ship the release",
    *,
    state: str = "open",
    updated_at: datetime = MADE,
    **files: str,
) -> GaiaTaskProjection:
    return {
        "id": doc_id,
        "files": {
            "canvas.md": "# canvas\n",
            "activity.md": "- 2026-01-01T00:00:00+00:00 started\n",
            "observations.md": "## Senders\n",
            "log.md": "- did a thing\n",
            **{f"{name}.md": body for name, body in files.items()},
        },
        "meta": {
            "title": title,
            "body": None,
            "assignee": "gaia",
            "state": state,
            "needs": None,
            "priority": "none",
            "is_reminder": False,
            "parent_id": None,
            "due_on": None,
            "due_time": None,
            "triggers": [],
            "waiting_for": None,
            "flags": [],
            "delivery": "now",
            "checklist": [],
            "created_at": MADE.isoformat(),
            "updated_at": updated_at.isoformat(),
            "completed_at": None,
        },
    }


def folders(root: Path) -> set[str]:
    tasks_root = root / gtv.GAIA_TASKS_DIRNAME
    return {p.name for p in tasks_root.iterdir() if p.is_dir()}


def markers(root: Path) -> set[str]:
    per_doc = gtv.gaia_tasks_per_doc_dir(root)
    return {p.name for p in per_doc.iterdir()} if per_doc.is_dir() else set()


def index_items(root: Path) -> list[str]:
    text = (root / gtv.GAIA_TASKS_DIRNAME / "index.md").read_text()
    return [line for line in text.splitlines() if line.startswith("- [")]


# ── the retired todos tree ────────────────────────────────────────────


@pytest.mark.parametrize("retired", ["user-todos", "todos"])
def test_the_old_todos_tree_is_taken_away_so_nobody_reads_a_list_nothing_updates(
    tmp_path: Path, retired: str
) -> None:
    old = tmp_path / "todos" / "buy-milk-00000002"
    old.mkdir(parents=True)
    write_readonly_body(old / "meta.json", "{}")
    (tmp_path / ".gaia" / retired).mkdir(parents=True)
    (tmp_path / f".gaia/{retired}.v").write_text("sig\n")

    materialize_gaia_tasks(tmp_path, [task(ID_A)], GUIDE)
    materialize_gaia_tasks(tmp_path, [task(ID_A)], GUIDE)

    assert not (tmp_path / "todos").exists()
    assert sorted(each.name for each in (tmp_path / ".gaia").iterdir()) == ["gaia-tasks"]


# ── materialize: layout and content ──────────────────────────────────


def test_a_task_is_projected_as_canvas_activity_log_and_meta_in_a_slug_shortid_folder(
    tmp_path: Path,
) -> None:
    materialize_gaia_tasks(
        tmp_path,
        [task(ID_A, "Ship the release", canvas="C", activity="A", observations="O", log="L")],
        GUIDE,
    )

    folder = tmp_path / gtv.GAIA_TASKS_DIRNAME / "ship-the-release-00000001"
    assert folder.is_dir()
    assert folder.joinpath("canvas.md").read_text() == "C"
    assert folder.joinpath("activity.md").read_text() == "A"
    assert folder.joinpath("observations.md").read_text() == "O"
    assert folder.joinpath("log.md").read_text() == "L"
    assert '"title": "Ship the release"' in folder.joinpath("meta.json").read_text()


def test_projected_bodies_are_read_only_so_a_raw_edit_cannot_silently_desync_them(
    tmp_path: Path,
) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A)], GUIDE)

    folder = tmp_path / gtv.GAIA_TASKS_DIRNAME / "ship-the-release-00000001"
    for name in ("canvas.md", "activity.md", "log.md", "meta.json"):
        assert folder.joinpath(name).stat().st_mode & 0o777 == 0o444, name


def test_the_task_folder_is_read_only_so_sed_i_cannot_replace_a_body(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip(
            "root bypasses directory mode bits; run this permission check as an unprivileged user"
        )
    # sed -i and rename-based writes never open the 0444 file — they only need
    # write permission on the directory. Seen on the dockered stack: sed -i on
    # canvas.md exited 0 and left a 0644 file the hash gate would never repaint.
    materialize_gaia_tasks(tmp_path, [task(ID_A)], GUIDE)

    folder = tmp_path / gtv.GAIA_TASKS_DIRNAME / "ship-the-release-00000001"
    assert folder.stat().st_mode & 0o777 == 0o555
    with pytest.raises(PermissionError):
        (folder / "canvas.md.tmp").write_text("x")


def test_a_read_only_folder_is_still_rewritten_when_the_body_changes(tmp_path: Path) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)

    written = materialize_gaia_tasks(
        tmp_path, [task(ID_A, "Alpha", canvas="# v2\n", updated_at=LATER)], GUIDE
    )

    folder = tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001"
    assert written == 1
    assert (folder / "canvas.md").read_text() == "# v2\n"
    assert folder.stat().st_mode & 0o777 == 0o555


def test_a_read_only_folder_is_still_removed_when_the_task_goes_stale(tmp_path: Path) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)

    materialize_gaia_tasks(tmp_path, [], GUIDE)

    assert not (tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001").exists()


def test_the_guide_and_index_are_writable_because_every_sync_rewrites_them(
    tmp_path: Path,
) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A)], GUIDE)

    tasks_root = tmp_path / gtv.GAIA_TASKS_DIRNAME
    assert tasks_root.joinpath("GUIDE.md").read_text() == GUIDE
    assert tasks_root.joinpath("GUIDE.md").stat().st_mode & 0o777 == 0o644
    assert tasks_root.joinpath("index.md").stat().st_mode & 0o777 == 0o644


def test_an_edited_guide_is_restored_from_the_shipped_copy_on_the_next_sync(
    tmp_path: Path,
) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A)], GUIDE)
    (tmp_path / gtv.GAIA_TASKS_DIRNAME / "GUIDE.md").write_text("agent scribbled here\n")

    materialize_gaia_tasks(tmp_path, [task(ID_A)], GUIDE)

    assert (tmp_path / gtv.GAIA_TASKS_DIRNAME / "GUIDE.md").read_text() == GUIDE


def test_a_user_with_no_gaia_tasks_still_gets_a_tree_saying_so(tmp_path: Path) -> None:
    written = materialize_gaia_tasks(tmp_path, [], GUIDE)

    assert written == 0
    assert folders(tmp_path) == set()
    assert "No active gaia-tasks." in (tmp_path / gtv.GAIA_TASKS_DIRNAME / "index.md").read_text()


# ── staleness: the database is the truth ────────────────────────────────────


def test_a_task_deleted_in_the_database_loses_its_folder_on_the_next_sync(tmp_path: Path) -> None:
    # The whole point of the projection: the agent must not keep reading a task
    # the user closed. A stale folder here is invisible until it acts on it.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha"), task(ID_B, "Beta")], GUIDE)

    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)

    assert folders(tmp_path) == {"alpha-00000001"}


def test_a_task_deleted_in_the_database_also_loses_its_per_doc_marker(tmp_path: Path) -> None:
    # A surviving marker outlives its folder, so if the id ever comes back the
    # hash gate says "unchanged" and the body is never re-materialized.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha"), task(ID_B, "Beta")], GUIDE)

    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)

    assert markers(tmp_path) == {f"{ID_A}.v"}


def test_deleting_every_task_empties_the_tree_without_taking_the_guide_with_it(
    tmp_path: Path,
) -> None:
    # The stale-folder sweep walks the tasks root, where GUIDE.md and index.md
    # also live; it must discriminate by directory, not just by name.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)

    materialize_gaia_tasks(tmp_path, [], GUIDE)

    assert folders(tmp_path) == set()
    assert markers(tmp_path) == set()
    assert (tmp_path / gtv.GAIA_TASKS_DIRNAME / "GUIDE.md").read_text() == GUIDE
    assert index_items(tmp_path) == []


def test_a_stale_folder_is_removed_even_though_its_bodies_are_read_only(
    tmp_path: Path,
) -> None:
    # Projected bodies are 0444; a plain rmtree that cannot chmod-and-retry
    # leaves the deleted task's folder behind forever.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)
    assert (
        tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001" / "canvas.md"
    ).stat().st_mode & 0o777 == 0o444

    materialize_gaia_tasks(tmp_path, [], GUIDE)

    assert not (tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001").exists()


def test_a_renamed_task_does_not_leave_a_second_folder_under_its_old_slug(
    tmp_path: Path,
) -> None:
    # Rename changes the folder name, so the write lands in a new directory and
    # the old one is only gone if the sweep actually runs.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Old name")], GUIDE)

    materialize_gaia_tasks(tmp_path, [task(ID_A, "New name")], GUIDE)

    assert folders(tmp_path) == {"new-name-00000001"}
    assert len(index_items(tmp_path)) == 1


def test_a_renamed_task_keeps_exactly_one_marker(tmp_path: Path) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Old name")], GUIDE)

    materialize_gaia_tasks(tmp_path, [task(ID_A, "New name")], GUIDE)

    assert markers(tmp_path) == {f"{ID_A}.v"}


@pytest.mark.parametrize(
    ("title_a", "title_b"),
    [
        ("Follow up with Alex", "Follow up with Alex"),
        (
            "Draft the quarterly board update deck for review by leadership",
            "Draft the quarterly board update deck for review by finance",
        ),
    ],
    ids=["identical titles", "titles sharing a 40-char prefix"],
)
def test_two_tasks_created_in_the_same_second_with_the_same_slug_get_separate_folders(
    tmp_path: Path, title_a: str, title_b: str
) -> None:
    # shortid is an ObjectId's 4-byte timestamp prefix: zero entropy within the
    # same second. Titles that slugify alike then collapse into one folder —
    # second body wins, and both markers get stamped so no later sync repairs it.
    docs = [task(SAME_SECOND_A, title_a), task(SAME_SECOND_B, title_b)]

    materialize_gaia_tasks(tmp_path, docs, GUIDE)

    assert len(folders(tmp_path)) == 2


# ── hash gating: rewrite only what changed ───────────────────────────


def test_re_running_a_sync_with_unchanged_tasks_rewrites_nothing(tmp_path: Path) -> None:
    # Steady-state turns must do zero body I/O; without the gate every agent
    # turn rewrites the whole tree on a network filesystem.
    docs = [task(ID_A, "Alpha"), task(ID_B, "Beta")]
    assert materialize_gaia_tasks(tmp_path, docs, GUIDE) == 2

    assert materialize_gaia_tasks(tmp_path, docs, GUIDE) == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("canvas", "# rewritten\n"),
        ("activity", "- 2026-01-02T00:00:00+00:00 finished\n"),
        ("observations", "## Senders\n### a@example.com\n"),
        ("log", "- newer entry\n"),
    ],
)
def test_editing_only_one_body_still_rewrites_the_folder(
    tmp_path: Path, field: str, value: str
) -> None:
    # The folder name is unchanged by a body edit, so updated_at is the only thing
    # that can notice; Postgres moves it on every write to the task.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)
    edited = task(ID_A, "Alpha", updated_at=LATER)
    assert edited["files"] is not None
    edited["files"][f"{field}.md"] = value

    written = materialize_gaia_tasks(tmp_path, [edited], GUIDE)

    assert written == 1
    assert (
        tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001" / f"{field}.md"
    ).read_text() == value


def test_completing_a_task_rewrites_its_meta_even_though_nothing_else_changed(
    tmp_path: Path,
) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha", state="open")], GUIDE)

    written = materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha", state="done")], GUIDE)

    assert written == 1
    meta = (tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001" / "meta.json").read_text()
    assert '"state": "done"' in meta


def test_a_folder_deleted_off_disk_is_rebuilt_even_though_its_marker_still_matches(
    tmp_path: Path,
) -> None:
    # Anything can eat the folder — a failed sync, a JuiceFS hiccup. The marker alone must not be trusted as proof the body is there.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)
    remove_tree(tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001")

    written = materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)

    assert written == 1
    assert (tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001" / "canvas.md").exists()


def test_a_task_that_fails_mid_write_is_not_stamped_as_synced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # log.md fails after canvas.md landed. Stamping the marker before the body
    # is fully on disk would freeze a half-written task in place — the gate
    # would report it clean on every subsequent sync.
    real_write = write_readonly_body

    def flaky(target: Path, content: str) -> None:
        if target.name == "log.md":
            raise OSError("ENOSPC")
        real_write(target, content)

    monkeypatch.setattr(gtv, "write_readonly_body", flaky)
    with pytest.raises(OSError, match="ENOSPC"):
        materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)
    assert markers(tmp_path) == set()

    monkeypatch.setattr(gtv, "write_readonly_body", real_write)
    assert materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE) == 1
    assert (tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001" / "log.md").exists()


def test_the_signature_follows_the_meta_never_the_bodies(
    tmp_path: Path,
) -> None:
    base = task(ID_A, "Alpha", canvas="C", log="L")

    assert per_doc_signature(base) != per_doc_signature(task(ID_A, "Alpha", updated_at=LATER))
    assert per_doc_signature(base) != per_doc_signature(task(ID_A, "Alpha", state="done"))
    assert per_doc_signature(base) == per_doc_signature(task(ID_A, "Alpha", canvas="C2", log="L2"))


def test_a_stale_folder_without_its_bodies_fails_loudly(tmp_path: Path) -> None:
    unloaded = task(ID_A, "Alpha")
    unloaded["files"] = None

    with pytest.raises(ValueError, match="files were not loaded"):
        materialize_gaia_tasks(tmp_path, [unloaded], GUIDE)


def test_only_a_task_written_since_or_whose_folder_is_gone_is_stale(tmp_path: Path) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha"), task(ID_B, "Beta")], GUIDE)
    remove_tree(tmp_path / gtv.GAIA_TASKS_DIRNAME / "beta-00000002")
    current = [task(ID_A, "Alpha"), task(ID_B, "Beta"), task(SAME_SECOND_A, "Gamma")]

    assert gtv.stale_task_ids(tmp_path, current) == [ID_B, SAME_SECOND_A]
    assert gtv.stale_task_ids(tmp_path, [task(ID_A, "Alpha", updated_at=LATER)]) == [ID_A]


# ── hostile titles: user-supplied, straight into a path ──────────────


def test_a_title_full_of_slashes_cannot_nest_the_task_under_new_directories(
    tmp_path: Path,
) -> None:
    # Titles come from the user. A path separator surviving into the folder name
    # scatters the projection across directories the sweep never revisits.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "reports/2026/q3")], GUIDE)

    assert folders(tmp_path) == {"reports-2026-q3-00000001"}


@pytest.mark.parametrize("title", ["../../etc/passwd", "..", "./.."])
def test_a_traversal_title_stays_inside_the_tasks_root(tmp_path: Path, title: str) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A, title)], GUIDE)

    tasks_root = tmp_path / gtv.GAIA_TASKS_DIRNAME
    (folder,) = [p for p in tasks_root.iterdir() if p.is_dir()]
    assert folder.resolve().parent == tasks_root.resolve()


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("🎉🎉🎉", "untitled-00000001"),
        ("   ", "untitled-00000001"),
        ("", "untitled-00000001"),
        ("Café — naïve résumé", "caf-na-ve-r-sum-00000001"),
    ],
)
def test_a_title_with_no_usable_ascii_still_yields_a_stable_folder_name(
    tmp_path: Path, title: str, expected: str
) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A, title)], GUIDE)

    assert folders(tmp_path) == {expected}


def test_an_absurdly_long_title_is_truncated_to_a_bounded_folder_name(tmp_path: Path) -> None:
    # Most filesystems cap a path component at 255 bytes; an untruncated title
    # would fail the mkdir outright.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "supercalifragilistic " * 60)], GUIDE)

    (name,) = folders(tmp_path)
    assert len(name) == len("-00000001") + 40
    assert name.endswith("-00000001")


# ── index.md ─────────────────────────────────────────────────────────


def test_the_index_lists_the_most_recently_updated_task_first(tmp_path: Path) -> None:
    # This is the agent's entry point into the tree; wrong order buries the task
    # the user just touched under months of finished ones.
    docs = [
        task(ID_A, "Older", updated_at=datetime(2026, 1, 1, tzinfo=UTC)),
        task(ID_B, "Newer", updated_at=datetime(2026, 6, 1, tzinfo=UTC)),
    ]

    materialize_gaia_tasks(tmp_path, docs, GUIDE)

    items = index_items(tmp_path)
    assert "Newer" in items[0]
    assert "Older" in items[1]


def test_the_index_says_where_each_task_stands_and_whose_it_is(tmp_path: Path) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha", state="waiting")], GUIDE)

    assert index_items(tmp_path) == [
        "- [waiting] `alpha-00000001`  Alpha  _(gaia's, updated 2026-01-01T00:00:00+00:00)_"
    ]


def test_the_index_says_when_a_task_is_due(tmp_path: Path) -> None:
    due = task(ID_A, "Alpha")
    due["meta"]["due_on"] = "2026-01-09"
    materialize_gaia_tasks(tmp_path, [due], GUIDE)

    (item,) = index_items(tmp_path)
    assert item.endswith("_(gaia's, due 2026-01-09, updated 2026-01-01T00:00:00+00:00)_")


def test_a_multi_line_title_cannot_break_the_index_into_extra_rows(tmp_path: Path) -> None:
    # A newline reaching index.md turns one task into two bogus list entries and
    # corrupts the agent's read of everything after it.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "line one\nline two")], GUIDE)

    text = (tmp_path / gtv.GAIA_TASKS_DIRNAME / "index.md").read_text()
    assert len(index_items(tmp_path)) == 1
    assert "line one line two" in text


def test_the_index_drops_a_task_the_same_sync_that_drops_its_folder(tmp_path: Path) -> None:
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha"), task(ID_B, "Beta")], GUIDE)

    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)

    items = index_items(tmp_path)
    assert len(items) == 1
    assert "Beta" not in items[0]


def test_the_index_names_the_folder_the_agent_has_to_open(tmp_path: Path) -> None:
    # A listed folder name that does not exist on disk sends the agent to a
    # dead path — the index is the only map it has.
    materialize_gaia_tasks(tmp_path, [task(ID_A, "Alpha")], GUIDE)

    (item,) = index_items(tmp_path)
    assert "`alpha-00000001`" in item
    assert (tmp_path / gtv.GAIA_TASKS_DIRNAME / "alpha-00000001").is_dir()


# ── catalog marker accessors ─────────────────────────────────────────


def test_the_catalog_marker_reads_back_what_was_written(tmp_path: Path) -> None:
    write_gaia_tasks_marker(tmp_path, "deadbeef")

    assert read_gaia_tasks_marker(tmp_path) == "deadbeef"
    assert gaia_tasks_marker_path(tmp_path) == tmp_path / ".gaia/gaia-tasks.v"


def test_an_unsynced_workspace_reports_no_catalog_marker(tmp_path: Path) -> None:
    # A missing marker must read as "never synced", not as a match against
    # whatever the caller compares it to.
    assert read_gaia_tasks_marker(tmp_path) is None


def test_the_catalog_marker_lives_outside_the_tree_the_sweep_prunes(tmp_path: Path) -> None:
    write_gaia_tasks_marker(tmp_path, "deadbeef")

    materialize_gaia_tasks(tmp_path, [], GUIDE)

    assert read_gaia_tasks_marker(tmp_path) == "deadbeef"
