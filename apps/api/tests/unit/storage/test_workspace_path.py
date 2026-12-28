"""WorkspacePath on a real folder: what it joins, follows, refuses and leaves behind.

test_workspace_containment.py runs the callers; here is what a user may do inside their own
folder, and what each verb answers when a place is not there.
"""

import os
from pathlib import Path
import stat

import pytest

from app.services.storage.workspace_path import WorkspacePath


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    folder = tmp_path / "users" / "me"
    folder.mkdir(parents=True)
    (tmp_path / "users" / "me-too").mkdir()
    (tmp_path / "users" / "me-too" / "theirs.txt").write_text("theirs")
    return folder


@pytest.fixture
def mine(folder: Path) -> WorkspacePath:
    return WorkspacePath(folder)


# ── joining ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("below", ["..", "../me-too/theirs.txt", "a/../../b", "/etc/passwd", "//x"])
def test_a_join_that_leaves_the_place_is_refused(mine: WorkspacePath, below: str) -> None:
    with pytest.raises(ValueError, match="escapes the workspace root"):
        mine / "sessions" / below


@pytest.mark.parametrize(
    ("below", "rel"),
    [("a/b.txt", "a/b.txt"), ("a/../b.txt", "b.txt"), ("./a//b", "a/b"), ("", "."), ("..a", "..a")],
)
def test_a_join_is_tidied(mine: WorkspacePath, below: str, rel: str) -> None:
    assert str((mine / below).rel) == rel


def test_a_place_knows_its_name_and_the_folder_it_is_in(mine: WorkspacePath) -> None:
    place = mine / "a" / "b.txt"
    assert place.name == "b.txt"
    assert place.parent == mine / "a"


def test_a_place_does_not_say_where_it_is_on_the_host(mine: WorkspacePath, folder: Path) -> None:
    place = mine / "a.txt"
    assert not isinstance(place, os.PathLike)
    assert str(folder) not in f"{place!r} {place}"


def test_a_missing_file_is_named_without_the_host_path(mine: WorkspacePath, folder: Path) -> None:
    folder.rmdir()
    with pytest.raises(FileNotFoundError) as raised:
        (mine / "a.txt").open()
    assert str(raised.value) == "[Errno 2] No such file or directory: 'a.txt'"


# ── a user's own links ───────────────────────────────────────────────


@pytest.fixture
def linked(folder: Path) -> Path:
    """Latest -> data (a folder), latest.txt -> data/report.txt, both in the user's folder."""
    (folder / "data").mkdir()
    (folder / "data" / "report.txt").write_text("mine")
    (folder / "latest").symlink_to("data", target_is_directory=True)
    (folder / "latest.txt").symlink_to("data/report.txt")
    return folder


def test_a_link_inside_the_folder_is_read_through(mine: WorkspacePath, linked: Path) -> None:
    assert (mine / "latest.txt").read_text() == "mine"
    assert (mine / "latest" / "report.txt").read_text() == "mine"
    assert [entry.name for entry in (mine / "latest").iterdir()] == ["report.txt"]
    assert (mine / "latest.txt").is_file()
    assert (mine / "latest").is_dir()
    assert (mine / "latest.txt").stat().st_size == 4


def test_a_link_inside_the_folder_is_written_through(mine: WorkspacePath, linked: Path) -> None:
    (mine / "latest.txt").write_text("newer")
    (mine / "latest" / "deep").mkdir()

    assert (linked / "latest.txt").is_symlink()
    assert (linked / "data" / "report.txt").read_text() == "newer"
    assert (linked / "data" / "deep").is_dir()


def test_removing_a_link_leaves_what_it_points_at(mine: WorkspacePath, linked: Path) -> None:
    (mine / "latest.txt").unlink()
    with pytest.raises(OSError, match="latest"):
        (mine / "latest").remove_tree()

    assert not (linked / "latest.txt").is_symlink()
    assert (linked / "data" / "report.txt").read_text() == "mine"


def test_a_link_is_listed_but_not_entered(mine: WorkspacePath, linked: Path) -> None:
    assert {str(place.rel) for place in mine.below()} == {
        "data",
        "data/report.txt",
        "latest",
        "latest.txt",
    }
    assert [str(place.rel) for place in mine.below(only_folders=True)] == ["data"]


def test_a_link_to_the_whole_folder_is_the_users_own(mine: WorkspacePath, folder: Path) -> None:
    (folder / "a.txt").write_text("mine")
    (folder / "home").symlink_to(".", target_is_directory=True)
    assert (mine / "home").is_dir()
    assert (mine / "home" / "a.txt").read_text() == "mine"


# ── what is not there, and what is not the user's ────────────────────


@pytest.mark.parametrize("target", ["../me-too", "../me-too/theirs.txt", "/etc", "../gone"])
def test_a_link_out_of_the_folder_counts_as_nothing_there(
    mine: WorkspacePath, folder: Path, target: str
) -> None:
    (folder / "out").symlink_to(target)
    out = mine / "out"

    assert out.is_symlink()
    assert out.readlink() == target
    assert (out.exists(), out.is_file(), out.is_dir()) == (False, False, False)
    for reach in (out.open, out.stat, out.mkdir, out.iterdir, lambda: out.write_text("x")):
        with pytest.raises(ValueError, match="escapes the workspace root"):
            reach()
    out.unlink()
    assert not (folder / "out").is_symlink()


def test_links_that_go_in_circles_count_as_missing(mine: WorkspacePath, folder: Path) -> None:
    (folder / "a").symlink_to("b")
    (folder / "b").symlink_to("a")
    assert not (mine / "a").exists()
    with pytest.raises(FileNotFoundError):
        (mine / "a").open()


def test_a_place_below_a_file_is_missing(mine: WorkspacePath, folder: Path) -> None:
    (folder / "file").write_text("x")
    assert not (mine / "file" / "x").exists()
    with pytest.raises(FileNotFoundError):
        (mine / "file" / "x").open()
    with pytest.raises(NotADirectoryError):
        (mine / "file" / "x").mkdir()


@pytest.mark.timeout(10)
def test_only_a_regular_file_opens(mine: WorkspacePath, folder: Path) -> None:
    """A pipe with no writer would hold a plain open() for ever."""
    os.mkfifo(folder / "pipe")
    (folder / "sub").mkdir()
    for name in ("pipe", "sub", "gone"):
        assert not (mine / name).is_file()
        with pytest.raises(FileNotFoundError):
            (mine / name).open()


def test_a_missing_file_is_unlinked_quietly(mine: WorkspacePath) -> None:
    (mine / "gone" / "a.txt").unlink()


# ── writing ──────────────────────────────────────────────────────────


def test_mkdir_makes_the_user_folder_too_and_is_fine_with_one_that_is_there(tmp_path: Path) -> None:
    place = WorkspacePath(tmp_path / "users" / "new") / "a" / "b"
    place.mkdir()
    place.mkdir()
    assert (tmp_path / "users" / "new" / "a" / "b").is_dir()


@pytest.mark.parametrize("durable", [False, True])
def test_a_write_replaces_the_whole_file(mine: WorkspacePath, folder: Path, durable: bool) -> None:
    (folder / "a.txt").write_text("a longer first version")
    (mine / "a.txt").write_bytes(b"short", durable=durable)
    assert (folder / "a.txt").read_bytes() == b"short"


def test_a_durable_write_waits_for_the_volume(
    mine: WorkspacePath, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced: list[int] = []
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(os.fstat(fd).st_size))
    (mine / "a.txt").write_bytes(b"12345")
    assert synced == []
    (mine / "a.txt").write_bytes(b"12345", durable=True)
    assert synced == [5]


def test_a_copy_keeps_mode_and_time(mine: WorkspacePath, folder: Path, tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"\x00body")
    source.chmod(0o444)
    os.utime(source, (1_000, 2_000))

    with source.open("rb") as file:
        (mine / "copy").copy_from(file)

    copied = (folder / "copy").stat()
    assert (folder / "copy").read_bytes() == b"\x00body"
    assert (stat.S_IMODE(copied.st_mode), copied.st_mtime) == (0o444, 2_000)


def test_chmod_changes_a_file_and_a_folder(mine: WorkspacePath, folder: Path) -> None:
    (mine / "sub").mkdir()
    (mine / "a.txt").write_text("x")
    (mine / "a.txt").chmod(0o444)
    (mine / "sub").chmod(0o555)
    assert stat.S_IMODE((folder / "a.txt").stat().st_mode) == 0o444
    assert stat.S_IMODE((folder / "sub").stat().st_mode) == 0o555


# ── removing ─────────────────────────────────────────────────────────


def test_a_tree_goes_whole_and_its_neighbours_stay(mine: WorkspacePath, folder: Path) -> None:
    (mine / "a" / "b").mkdir()
    (mine / "a" / "b" / "c.txt").write_text("x")
    (mine / "keep").mkdir()

    (mine / "a").remove_tree()

    assert [entry.name for entry in folder.iterdir()] == ["keep"]


def test_the_users_whole_folder_can_go(mine: WorkspacePath, folder: Path) -> None:
    (mine / "a").mkdir()
    mine.remove_tree()
    assert not folder.exists()
    assert (folder.parent / "me-too" / "theirs.txt").exists()


def test_a_tree_that_will_not_go_raises_unless_told_not_to(
    mine: WorkspacePath, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (mine / "a").mkdir()
    (mine / "a" / "b.txt").write_text("x")

    def refuse(path: str, *, dir_fd: int | None = None) -> None:
        raise PermissionError(path)

    monkeypatch.setattr(os, "unlink", refuse)

    (mine / "a").remove_tree(ignore_errors=True)
    with pytest.raises(PermissionError):
        (mine / "a").remove_tree()
    assert (folder / "a" / "b.txt").exists()


def test_rmdir_takes_only_an_empty_folder(mine: WorkspacePath, folder: Path) -> None:
    (mine / "a" / "b").mkdir()
    with pytest.raises(OSError, match="not empty"):
        (mine / "a").rmdir()
    (mine / "a" / "b").rmdir()
    assert (mine / "a").iterdir() == []


def test_children_come_after_the_folder_they_are_in(mine: WorkspacePath) -> None:
    for rel in ("a/b/c", "a/d", "e"):
        (mine / rel).mkdir()
    order = [str(place.rel) for place in mine.below()]
    assert sorted(order) == ["a", "a/b", "a/b/c", "a/d", "e"]
    assert order.index("a") < order.index("a/b") < order.index("a/b/c")


def test_no_file_stays_open(mine: WorkspacePath, folder: Path) -> None:
    """Each verb closes every folder it went through, also when it is refused."""
    (folder / "out").symlink_to("../me-too")
    (mine / "a" / "b").mkdir()
    before = len(list(Path("/dev/fd").iterdir()))
    for _ in range(5):
        (mine / "a" / "b" / "c.txt").write_text("x")
        (mine / "a" / "b" / "c.txt").read_text()
        (mine / "a" / "b" / "c.txt").chmod(0o644)
        mine.below()
        for refused in (mine / "out" / "x", mine / "a" / "gone" / "x", mine / "a" / "b"):
            with pytest.raises((ValueError, FileNotFoundError)):
                refused.open()
    assert len(list(Path("/dev/fd").iterdir())) == before
