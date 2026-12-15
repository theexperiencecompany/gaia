"""The memory workspace's projection: what Postgres rows become as files on disk."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import os
from pathlib import Path
import stat
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.constants.memory import PROJECTION_JOURNAL_DAYS
from app.db.repositories.users import user_repository
from app.db.tables.memory import MemoryEpisodeEntry
from app.memory import pg_store, projection
from app.memory.projection import MemoryFileProjection, materialize_memory
from app.services import memory_fs


async def test_a_journal_day_projects_its_entries_and_summary_as_one_page() -> None:
    day = SimpleNamespace(
        date=date(2026, 3, 5),
        entries=[MemoryEpisodeEntry(time="09:00", text="drafted the email", source="")],
        summary="Busy morning.",
    )
    empty_day = SimpleNamespace(date=date(2026, 3, 4), entries=[], summary=None)
    with (
        patch.object(pg_store, "get_documents", new=AsyncMock(return_value=[])),
        patch.object(pg_store, "get_episodes_range", new=AsyncMock(return_value=[empty_day, day])),
        patch.object(pg_store, "get_all_live_memories", new=AsyncMock(return_value=[])),
    ):
        projections = await memory_fs._fetch_projections("u1")

    assert projections == [
        {
            "id": "journal:2026-03-05",
            "path": "journal/2026-03-05.md",
            "content": (
                "# 2026-03-05\n\n- 09:00 drafted the email\n\n## Summary\n\nBusy morning.\n"
            ),
        }
    ]


async def test_the_projected_journal_window_ends_on_the_users_today_not_utcs() -> None:
    kolkata_user = SimpleNamespace(timezone="Asia/Kolkata")
    with (
        time_machine.travel(datetime(2026, 6, 14, 20, 0, tzinfo=UTC), tick=False),
        patch.object(
            user_repository,
            "get",
            new=AsyncMock(side_effect=lambda user_id: kolkata_user if user_id == "u1" else None),
        ),
        patch.object(pg_store, "get_documents", new=AsyncMock(return_value=[])) as documents,
        patch.object(pg_store, "get_episodes_range", new=AsyncMock(return_value=[])) as episodes,
        patch.object(pg_store, "get_all_live_memories", new=AsyncMock(return_value=[])) as memories,
    ):
        await memory_fs._fetch_projections("u1")

    documents.assert_awaited_once_with("u1")
    memories.assert_awaited_once_with("u1")
    episodes.assert_awaited_once_with(
        "u1", date(2026, 6, 15) - timedelta(days=PROJECTION_JOURNAL_DAYS - 1), date(2026, 6, 15)
    )


@pytest.mark.regression
def test_materialize_memory_blocks_paths_outside_the_memory_root(tmp_path: Path) -> None:
    materialize_memory(
        tmp_path,
        [{"id": "evil", "path": "../escaped.md", "content": "pwn"}],
        "# Guide\n",
    )

    assert not (tmp_path / "escaped.md").exists()


@pytest.mark.regression
def test_materialize_memory_does_not_follow_symlinked_directory(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    user_root = tmp_path / "user"
    (user_root / "memory").mkdir(parents=True)
    (user_root / "memory" / "facts").symlink_to(outside, target_is_directory=True)

    with pytest.raises(OSError):
        materialize_memory(
            user_root,
            [{"id": "evil", "path": "facts/work.md", "content": "secret"}],
            "# Guide\n",
        )

    assert not (outside / "work.md").exists()


@pytest.mark.regression
def test_materialize_memory_replaces_a_symlink_file_instead_of_writing_through(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("keep", encoding="utf-8")
    user_root = tmp_path / "user"
    (user_root / "memory" / "facts").mkdir(parents=True)
    (user_root / "memory" / "facts" / "work.md").symlink_to(outside)

    written = materialize_memory(
        user_root,
        [{"id": "fact", "path": "facts/work.md", "content": "projected"}],
        "# Guide\n",
    )

    assert written == 1
    assert outside.read_text(encoding="utf-8") == "keep"
    target = user_root / "memory" / "facts" / "work.md"
    assert not target.is_symlink()
    assert target.read_text(encoding="utf-8") == "projected"


@pytest.mark.regression
def test_materialize_memory_blocks_directory_swap_during_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    user_root = tmp_path / "user"
    (user_root / "memory" / "facts").mkdir(parents=True)

    original = projection._projected_file_matches

    def swap_after_parent_opened(dir_fd: int, name: str, expected: str) -> bool:
        facts = user_root / "memory" / "facts"
        facts.rename(user_root / "memory" / "facts-old")
        facts.symlink_to(outside, target_is_directory=True)
        return original(dir_fd, name, expected)

    monkeypatch.setattr(projection, "_projected_file_matches", swap_after_parent_opened)

    written = materialize_memory(
        user_root,
        [{"id": "fact", "path": "facts/work.md", "content": "projected"}],
        "# Guide\n",
    )

    assert written == 1
    assert not (outside / "work.md").exists()


@pytest.mark.parametrize(
    "path",
    ["", "/abs", "a\\b", "a\x00b", "a//b", "a/./b", "a/..", "..", "."],
)
def test_safe_relative_parts_rejects_unsafe_paths(path: str) -> None:
    assert projection._safe_relative_parts(path) is None


def test_safe_relative_parts_accepts_plain_components_and_xxxx() -> None:
    assert projection._safe_relative_parts("facts/cat.md") == ("facts", "cat.md")
    assert projection._safe_relative_parts("XXXX") == ("XXXX",)


def test_open_subdirs_creates_missing_directories_with_mode_and_can_require_existing(
    tmp_path: Path,
) -> None:
    root_fd = os.open(tmp_path, projection._DIRECTORY_FLAGS)
    try:
        previous_umask = os.umask(0)
        try:
            fd = projection._open_subdirs(root_fd, ["a", "b"], create=True)
        finally:
            os.umask(previous_umask)
        try:
            assert stat.S_ISDIR(os.fstat(fd).st_mode)
            assert stat.S_IMODE((tmp_path / "a" / "b").stat().st_mode) == 0o755
        finally:
            os.close(fd)
        reused_fd = projection._open_subdirs(root_fd, ["a", "b"], create=True)
        os.close(reused_fd)
        with pytest.raises(FileNotFoundError):
            projection._open_subdirs(root_fd, ["missing"], create=False)
    finally:
        os.close(root_fd)


def test_projected_file_matches_reads_relative_to_dir_fd(tmp_path: Path) -> None:
    directory = tmp_path / "dir"
    directory.mkdir()
    (directory / "same").write_text("expected", encoding="utf-8")
    (directory / "other").write_text("different", encoding="utf-8")
    (directory / "bad-utf8").write_bytes(b"\xff")
    (directory / "link").symlink_to(directory / "same")
    dir_fd = os.open(directory, projection._DIRECTORY_FLAGS)
    try:
        assert projection._projected_file_matches(dir_fd, "same", "expected") is True
        assert projection._projected_file_matches(dir_fd, "other", "expected") is False
        assert projection._projected_file_matches(dir_fd, "missing", "expected") is False
        assert projection._projected_file_matches(dir_fd, "bad-utf8", "expected") is False
        assert projection._projected_file_matches(dir_fd, "link", "expected") is False
    finally:
        os.close(dir_fd)


def test_write_projected_file_rejects_unsafe_path_with_reason(tmp_path: Path) -> None:
    root_fd = os.open(tmp_path, projection._DIRECTORY_FLAGS)
    try:
        with pytest.raises(ValueError, match="unsafe memory projection path"):
            projection._write_projected_file(root_fd, "../escaped.md", "content")
    finally:
        os.close(root_fd)


def test_materialize_memory_creates_nested_paths_and_counts_each_rewrite(
    tmp_path: Path,
) -> None:
    docs: list[MemoryFileProjection] = [
        {"id": "a", "path": "facts/nested/one.md", "content": "one"},
        {"id": "b", "path": "facts/two.md", "content": "two"},
    ]

    assert materialize_memory(tmp_path, docs, "# Guide\n") == 2
    assert (tmp_path / "memory" / "facts" / "nested" / "one.md").read_text() == "one"
    assert (tmp_path / "memory" / "facts" / "two.md").read_text() == "two"
    assert materialize_memory(tmp_path, docs, "# Guide\n") == 0


def test_materialize_memory_creates_new_files_with_0600_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_open = os.open
    created_modes: list[int] = []

    def spy_open(path: str, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if flags & os.O_CREAT:
            created_modes.append(mode)
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", spy_open)

    materialize_memory(
        tmp_path,
        [{"id": "a", "path": "facts/work.md", "content": "projected"}],
        "# Guide\n",
    )

    assert created_modes == [0o600]


def test_materialize_memory_writes_full_content_across_partial_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_write = os.write

    def partial_write(fd: int, data: bytes | bytearray | memoryview) -> int:
        return real_write(fd, bytes(data)[:2])

    monkeypatch.setattr(os, "write", partial_write)

    written = materialize_memory(
        tmp_path,
        [{"id": "a", "path": "facts/work.md", "content": "abcdef"}],
        "# Guide\n",
    )

    assert written == 1
    assert (tmp_path / "memory" / "facts" / "work.md").read_text() == "abcdef"


def test_materialize_memory_continues_after_a_blocked_document(tmp_path: Path) -> None:
    written = materialize_memory(
        tmp_path,
        [
            {"id": "bad", "path": "../bad.md", "content": "bad"},
            {"id": "good", "path": "facts/good.md", "content": "good"},
        ],
        "# Guide\n",
    )

    assert written == 1
    assert (tmp_path / "memory" / "facts" / "good.md").read_text() == "good"


async def test_materialize_memory_propagates_filesystem_errors_and_retries_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "memory" / "facts" / "work.md"
    target.parent.mkdir(parents=True)
    target.write_text("old", encoding="utf-8")

    real_open = os.open
    failed = False

    def fail_once(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        nonlocal failed
        if path == "work.md" and flags & os.O_CREAT and not failed:
            failed = True
            raise PermissionError("temporary filesystem failure")
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", fail_once)

    with pytest.raises(PermissionError):
        materialize_memory(
            tmp_path,
            [{"id": "fact", "path": "facts/work.md", "content": "new"}],
            "# Guide\n",
        )
    assert not target.exists()

    assert (
        materialize_memory(
            tmp_path,
            [{"id": "fact", "path": "facts/work.md", "content": "new"}],
            "# Guide\n",
        )
        == 1
    )
    assert target.read_text(encoding="utf-8") == "new"


def test_open_subdirs_refuses_a_symlinked_component_with_an_oserror(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "facts").symlink_to(outside, target_is_directory=True)
    root_fd = os.open(tmp_path, projection._DIRECTORY_FLAGS)
    try:
        with pytest.raises(OSError):
            projection._open_subdirs(root_fd, ["facts"], create=True)
    finally:
        os.close(root_fd)


def test_open_subdirs_refuses_a_file_component_with_an_oserror(tmp_path: Path) -> None:
    (tmp_path / "facts").write_text("not a directory", encoding="utf-8")
    root_fd = os.open(tmp_path, projection._DIRECTORY_FLAGS)
    try:
        with pytest.raises(OSError):
            projection._open_subdirs(root_fd, ["facts", "nested"], create=True)
    finally:
        os.close(root_fd)


def test_materialize_memory_aborts_when_a_valid_path_is_obstructed(tmp_path: Path) -> None:
    memory = tmp_path / "memory"
    memory.mkdir()
    (memory / "facts").write_text("blocking file", encoding="utf-8")

    with pytest.raises(NotADirectoryError):
        materialize_memory(
            tmp_path,
            [{"id": "fact", "path": "facts/work.md", "content": "new"}],
            "# Guide\n",
        )

    assert (memory / "facts").read_text(encoding="utf-8") == "blocking file"
