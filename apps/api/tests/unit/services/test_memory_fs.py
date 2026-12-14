"""The memory workspace's projection: what Postgres rows become as files on disk."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.constants.memory import PROJECTION_JOURNAL_DAYS
from app.db.repositories.users import user_repository
from app.db.tables.memory import MemoryEpisodeEntry
from app.memory import pg_store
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


def test_materialize_memory_blocks_paths_outside_the_memory_root(tmp_path: Path) -> None:
    from app.memory.projection import materialize_memory

    materialize_memory(
        tmp_path,
        [{"id": "evil", "path": "../escaped.md", "content": "pwn"}],
        "# Guide\n",
    )

    assert not (tmp_path / "escaped.md").exists()


def test_materialize_memory_does_not_follow_symlinked_directory(tmp_path: Path) -> None:
    from app.memory.projection import materialize_memory

    outside = tmp_path / "outside"
    outside.mkdir()
    user_root = tmp_path / "user"
    (user_root / "memory").mkdir(parents=True)
    (user_root / "memory" / "facts").symlink_to(outside, target_is_directory=True)

    materialize_memory(
        user_root,
        [{"id": "evil", "path": "facts/work.md", "content": "secret"}],
        "# Guide\n",
    )

    assert not (outside / "work.md").exists()


def test_materialize_memory_replaces_a_symlink_file_instead_of_writing_through(
    tmp_path: Path,
) -> None:
    from app.memory.projection import materialize_memory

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


def test_materialize_memory_blocks_directory_swap_during_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.memory import projection
    from app.memory.projection import materialize_memory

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
