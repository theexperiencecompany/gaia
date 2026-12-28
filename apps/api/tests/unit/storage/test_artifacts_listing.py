"""Layer 2 — artifact listing: the os.scandir walk + stat_artifact.

_list_files is pure (takes a Path) so it runs against a real tmpdir — this is
filesystem logic, the filesystem is the boundary, not something to mock. The
stat_artifact tests patch the JuiceFS mount root to a tmpdir, including a
SYMLINKED root to lock in the resolve-anchor fix.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterator
from contextlib import AbstractContextManager, contextmanager
import errno
import os
from pathlib import Path

import pytest

from app.services.storage.sessions.artifacts import (
    ArtifactsScanIncomplete,
    SessionRole,
    _list_files,
    list_artifacts,
    pin_session_artifact,
    resolve_session_path,
    stat_artifact,
)
from app.services.storage.workspace_path import WorkspacePath


def _write(base: Path, rel: str, data: str = "x") -> None:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data)


class _FakeEntry:
    """A regular-file DirEntry double, optionally failing its stat like a flaky JuiceFS read."""

    def __init__(self, name: str, error: type[OSError] | None = None) -> None:
        self.name = name
        self._error = error

    def is_symlink(self) -> bool:
        return False

    def is_dir(self, follow_symlinks: bool = True) -> bool:
        return False

    def is_file(self, follow_symlinks: bool = True) -> bool:
        return True

    def stat(self, follow_symlinks: bool = True) -> os.stat_result:
        assert follow_symlinks is False, "an entry is described as it is, never as what it links to"
        if self._error is not None:
            raise self._error(errno.EIO, "read failed")
        return os.stat_result((0o100644, 0, 0, 1, 0, 0, 7, 1_000.0, 1_000.0, 1_000.0))


def _scandir_yielding(
    *entries: object,
) -> Callable[[int], AbstractContextManager[Iterator[object]]]:
    @contextmanager
    def fake(_folder: int) -> Generator[Iterator[object]]:
        yield iter(entries)

    return fake


def _scandir_failing(_folder: int) -> AbstractContextManager[Iterator[object]]:
    raise OSError(errno.EIO, "Input/output error")


# ---- _list_files (pure, real tmpdir) ---------------------------------------


def test_lists_files_recursively_with_relative_paths(tmp_path: Path) -> None:
    _write(tmp_path, "top.txt", "ab")
    _write(tmp_path, "a/deep.md", "xyz")
    _write(tmp_path, "a/b/nested.json", "{}")

    out = _list_files(WorkspacePath(tmp_path))
    by_path = {i.path: i for i in out}
    assert set(by_path) == {"top.txt", "a/deep.md", "a/b/nested.json"}
    assert by_path["top.txt"].size_bytes == 2
    assert by_path["a/deep.md"].content_type == "text/markdown"


def test_output_is_sorted_by_path(tmp_path: Path) -> None:
    for rel in ["z.txt", "a.txt", "m/n.txt"]:
        _write(tmp_path, rel)
    paths = [i.path for i in _list_files(WorkspacePath(tmp_path))]
    assert paths == sorted(paths)


def test_symlinks_are_skipped_not_followed(tmp_path: Path) -> None:
    _write(tmp_path, "real.txt", "ok")
    (tmp_path / "evil_file.lnk").symlink_to("/etc/passwd")
    (tmp_path / "evil_dir").symlink_to("/etc", target_is_directory=True)  # must NOT be walked into

    paths = {i.path for i in _list_files(WorkspacePath(tmp_path))}
    assert paths == {"real.txt"}, f"symlinks leaked into the listing: {paths}"


def test_missing_base_returns_empty(tmp_path: Path) -> None:
    assert _list_files(WorkspacePath(tmp_path) / "does-not-exist") == []


def test_a_base_that_is_a_link_out_of_the_folder_is_empty_and_never_complete(
    tmp_path: Path,
) -> None:
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "artifacts").symlink_to("../elsewhere")
    base = WorkspacePath(tmp_path / "mine") / "artifacts"

    assert _list_files(base) == []
    with pytest.raises(ArtifactsScanIncomplete):
        _list_files(base, complete_required=True)


def test_empty_dir_returns_empty(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    assert _list_files(WorkspacePath(tmp_path) / "empty") == []


def test_an_unreadable_dir_is_empty_by_default_and_raises_naming_it_when_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, "report.csv")
    monkeypatch.setattr(os, "scandir", _scandir_failing)

    assert _list_files(WorkspacePath(tmp_path)) == []
    with pytest.raises(ArtifactsScanIncomplete) as raised:
        _list_files(WorkspacePath(tmp_path), complete_required=True)
    assert str(raised.value) == "."


def test_an_unreadable_entry_raises_naming_the_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _FakeEntry("report.csv", OSError)
    monkeypatch.setattr(os, "scandir", _scandir_yielding(entry))

    assert _list_files(WorkspacePath(tmp_path)) == []
    with pytest.raises(ArtifactsScanIncomplete) as raised:
        _list_files(WorkspacePath(tmp_path), complete_required=True)
    assert str(raised.value) == "report.csv"


def test_an_entry_that_vanished_mid_walk_does_not_stop_the_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        os,
        "scandir",
        _scandir_yielding(
            _FakeEntry("gone.csv", FileNotFoundError),
            _FakeEntry("kept.csv"),
        ),
    )

    for complete_required in (False, True):
        listed = _list_files(WorkspacePath(tmp_path), complete_required=complete_required)
        assert [info.path for info in listed] == ["kept.csv"]
        assert listed[0].size_bytes == 7


# ---- stat_artifact / list_artifacts (patched mount root) -------------------


@pytest.fixture
def mount(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "jfs"
    root.mkdir()
    monkeypatch.setattr("app.services.storage.juicefs._mount_root", lambda: root)
    # _is_mounted() checks .is_mount() which returns False for a tmpdir; patch it
    # so _require_mount() doesn't raise JuiceFSUnavailable in tests.
    monkeypatch.setattr("app.services.storage.juicefs._is_mounted", lambda: True)
    return root


def _artifacts_dir(mount: Path, user: str, conv: str) -> Path:
    d = mount / "users" / user / "sessions" / conv / "artifacts"
    d.mkdir(parents=True, exist_ok=True)
    return d


async def test_list_artifacts_reads_session_tree(mount: Path) -> None:
    adir = _artifacts_dir(mount, "u1", "c1")
    (adir / "out.md").write_text("hello")
    (adir / "sub").mkdir()
    (adir / "sub" / "x.json").write_text("{}")

    out = await list_artifacts("u1", "c1")
    assert {i.path for i in out} == {"out.md", "sub/x.json"}


async def test_list_artifacts_raises_when_completeness_is_required_and_the_tree_is_unreadable(
    mount: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _artifacts_dir(mount, "u1", "c1")
    monkeypatch.setattr(os, "scandir", _scandir_failing)

    assert await list_artifacts("u1", "c1") == []
    with pytest.raises(ArtifactsScanIncomplete):
        await list_artifacts("u1", "c1", complete_required=True)


@pytest.mark.parametrize(("target_name", "pinned_as"), [(None, "r.md"), ("kept.md", "kept.md")])
async def test_pin_copies_the_artifact_into_the_pinned_folder(
    mount: Path, target_name: str | None, pinned_as: str
) -> None:
    (_artifacts_dir(mount, "u1", "c1") / "r.md").write_text("hello")

    where = await pin_session_artifact("u1", "c1", "r.md", target_name)

    assert where == f"/workspace/pinned/{pinned_as}"
    assert (mount / "users" / "u1" / "pinned" / pinned_as).read_text() == "hello"


async def test_pin_judges_the_pinned_folder_as_it_is_when_it_writes(
    mount: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (_artifacts_dir(mount, "u1", "c1") / "r.md").write_text("hello")
    elsewhere = mount / "users" / "u2" / "pinned"
    elsewhere.mkdir(parents=True)
    make_folder = WorkspacePath.mkdir

    def make_then_swap(folder: WorkspacePath) -> None:
        make_folder(folder)
        pinned = mount / "users" / "u1" / "pinned"
        pinned.rmdir()
        pinned.symlink_to(elsewhere)

    monkeypatch.setattr(WorkspacePath, "mkdir", make_then_swap)

    with pytest.raises(ValueError, match="escapes"):
        await pin_session_artifact("u1", "c1", "r.md")

    assert list(elsewhere.iterdir()) == []


@pytest.mark.parametrize(
    ("role", "folder"), [("artifacts", "artifacts"), ("uploaded", "user-uploaded")]
)
async def test_resolve_session_path_names_the_file_under_its_roles_folder(
    mount: Path, role: SessionRole, folder: str
) -> None:
    session = mount / "users" / "u1" / "sessions" / "c1"
    (session / folder / "sub").mkdir(parents=True)
    (session / folder / "sub" / "r.md").write_text(role)

    found = await resolve_session_path("u1", "c1", role, "sub/r.md")

    assert found.read_text() == role


async def test_stat_artifact_returns_info_for_regular_file(mount: Path) -> None:
    adir = _artifacts_dir(mount, "u1", "c1")
    (adir / "r.md").write_text("hello")
    info = await stat_artifact("u1", "c1", "r.md")
    assert info is not None
    assert info.path == "r.md"
    assert info.size_bytes == 5
    assert info.content_type == "text/markdown"


async def test_stat_artifact_returns_none_for_missing(mount: Path) -> None:
    _artifacts_dir(mount, "u1", "c1")
    assert await stat_artifact("u1", "c1", "nope.md") is None


async def test_stat_artifact_returns_none_for_directory(mount: Path) -> None:
    adir = _artifacts_dir(mount, "u1", "c1")
    (adir / "adir").mkdir()
    assert await stat_artifact("u1", "c1", "adir") is None


async def test_stat_artifact_path_is_clean_when_mount_root_is_symlinked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Regression: a path anchored on the unresolved mount root came out
    # '../'-laden and broke the artifact-event key.
    real = tmp_path / "real_mount"
    real.mkdir()
    link = tmp_path / "link_mount"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setattr("app.services.storage.juicefs._mount_root", lambda: link)
    monkeypatch.setattr("app.services.storage.juicefs._is_mounted", lambda: True)

    adir = real / "users" / "u1" / "sessions" / "c1" / "artifacts"
    adir.mkdir(parents=True)
    (adir / "report.md").write_text("hi")

    info = await stat_artifact("u1", "c1", "report.md")
    assert info is not None
    assert info.path == "report.md", (
        f"expected clean relative path, got {info.path!r} — relpath anchored on "
        f"the unresolved (symlinked) base"
    )
