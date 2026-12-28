"""The memory workspace's projection: what Postgres rows become as files on disk."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import os
from pathlib import Path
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
from app.services.storage.workspace_path import WorkspacePath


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
        WorkspacePath(tmp_path),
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

    with pytest.raises(ValueError, match="workspace root"):
        materialize_memory(
            WorkspacePath(user_root),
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
        WorkspacePath(user_root),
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

    original = projection.matches_text

    def swap_after_the_look(target: WorkspacePath, expected: str) -> bool:
        matches = original(target, expected)
        facts = user_root / "memory" / "facts"
        facts.rename(user_root / "memory" / "facts-old")
        facts.symlink_to(outside, target_is_directory=True)
        return matches

    monkeypatch.setattr(projection, "matches_text", swap_after_the_look)

    with pytest.raises(ValueError, match="workspace root"):
        materialize_memory(
            WorkspacePath(user_root),
            [{"id": "fact", "path": "facts/work.md", "content": "projected"}],
            "# Guide\n",
        )

    assert not (outside / "work.md").exists()


def test_materialize_memory_creates_nested_paths_and_counts_each_rewrite(
    tmp_path: Path,
) -> None:
    docs: list[MemoryFileProjection] = [
        {"id": "a", "path": "facts/nested/one.md", "content": "one"},
        {"id": "b", "path": "facts/two.md", "content": "two"},
    ]

    assert materialize_memory(WorkspacePath(tmp_path), docs, "# Guide\n") == 2
    assert (tmp_path / "memory" / "facts" / "nested" / "one.md").read_text() == "one"
    assert (tmp_path / "memory" / "facts" / "two.md").read_text() == "two"
    assert materialize_memory(WorkspacePath(tmp_path), docs, "# Guide\n") == 0


def test_materialize_memory_continues_after_a_blocked_document(tmp_path: Path) -> None:
    written = materialize_memory(
        WorkspacePath(tmp_path),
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
            WorkspacePath(tmp_path),
            [{"id": "fact", "path": "facts/work.md", "content": "new"}],
            "# Guide\n",
        )
    assert not target.exists()

    assert (
        materialize_memory(
            WorkspacePath(tmp_path),
            [{"id": "fact", "path": "facts/work.md", "content": "new"}],
            "# Guide\n",
        )
        == 1
    )
    assert target.read_text(encoding="utf-8") == "new"


def test_materialize_memory_aborts_when_a_valid_path_is_obstructed(tmp_path: Path) -> None:
    memory = tmp_path / "memory"
    memory.mkdir()
    (memory / "facts").write_text("blocking file", encoding="utf-8")

    with pytest.raises(NotADirectoryError):
        materialize_memory(
            WorkspacePath(tmp_path),
            [{"id": "fact", "path": "facts/work.md", "content": "new"}],
            "# Guide\n",
        )

    assert (memory / "facts").read_text(encoding="utf-8") == "blocking file"
