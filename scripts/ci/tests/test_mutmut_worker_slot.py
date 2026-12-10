"""worker_slot: processes running at once (parallel mutants) each get their own test-services slot."""

from __future__ import annotations

import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "test"))

import worker_slot


def _claim_in_child(slot_dir: Path, slots: int, report: Path, hold: tuple[int, int]) -> int:
    """Fork a child that claims a slot, writes it to report, and keeps it until the parent closes hold."""
    pid = os.fork()
    if pid == 0:
        os.close(hold[1])
        worker_slot._held.clear()
        try:
            slot = worker_slot.claim_slot(slot_dir, slots)
        except RuntimeError:
            report.write_text("none")
            os._exit(0)
        report.write_text(str(slot))
        os.read(hold[0], 1)
        os._exit(0)
    return pid


def test_children_running_at_once_claim_different_slots(tmp_path: Path) -> None:
    hold_read, hold_write = os.pipe()
    reports = [tmp_path / f"child-{n}" for n in range(3)]
    pids = []
    for report in reports:
        pids.append(_claim_in_child(tmp_path, 2, report, (hold_read, hold_write)))
        while not report.exists():
            pass

    claimed = [report.read_text() for report in reports]
    os.close(hold_write)
    for pid in pids:
        os.waitpid(pid, 0)

    assert claimed == ["0", "1", "none"]


def test_a_slot_is_free_again_once_its_child_exits(tmp_path: Path) -> None:
    hold_read, hold_write = os.pipe()
    first = _claim_in_child(tmp_path, 1, tmp_path / "first", (hold_read, hold_write))
    while not (tmp_path / "first").exists():
        pass
    os.close(hold_write)
    os.waitpid(first, 0)

    assert worker_slot.claim_slot(tmp_path, 1) == 0


def test_a_process_names_itself_after_the_slot_it_claims(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(worker_slot.SLOT_DIR_ENV, str(tmp_path))
    monkeypatch.setenv(worker_slot.SLOT_COUNT_ENV, "4")
    monkeypatch.setattr(worker_slot, "_held", [])
    worker_slot.claim_slot(tmp_path, 4)
    monkeypatch.setattr(worker_slot, "_held", [])

    worker_slot.enter_own_slot()
    worker_slot.enter_own_slot()

    assert os.environ[worker_slot.XDIST_WORKER_ENV] == "gw1"
