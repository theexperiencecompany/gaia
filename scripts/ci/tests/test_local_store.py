"""lib/local_store.py: records several worktrees read, write and clean at once."""

from __future__ import annotations

import os
from pathlib import Path
import time

from lib import local_store
import pytest


def test_a_record_is_never_seen_half_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bool] = []
    record = tmp_path / "store" / "a.json"
    write = Path.write_text

    def slow_write(self: Path, text: str) -> int:
        seen.append(record.exists())
        written = write(self, text)
        seen.append(record.exists())
        return written

    monkeypatch.setattr(Path, "write_text", slow_write)
    local_store.publish(record, "{}")

    assert seen == [False, False]
    assert record.read_text() == "{}"
    assert [p.name for p in record.parent.iterdir()] == ["a.json"]


def test_an_old_record_is_dropped_and_one_another_worktree_dropped_first_is_no_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("new", "old"):
        (tmp_path / name).write_text("")
    past = time.time() - local_store.KEPT_SECONDS - 60
    os.utime(tmp_path / "old", (past, past))
    listed = [tmp_path / "gone", tmp_path / "old", tmp_path / "new"]
    monkeypatch.setattr(Path, "iterdir", lambda _self: iter(listed))

    local_store.forget_old(tmp_path)

    assert (tmp_path / "new").exists()
    assert not (tmp_path / "old").exists()
