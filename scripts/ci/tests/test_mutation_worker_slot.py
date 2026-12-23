"""The worker-slot plugin: each mutant child running at once gets its own xdist worker id.

Driven as real pytest runs with `-p mutmut_worker_slot`, with the slots other
children hold played by separate processes, because a POSIX lock is per process.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

CI = Path(__file__).resolve().parent.parent
PLUGINS = CI.parent / "test"
MUTANT = "app.services.x.x_total__mutmut_1"
# Holds slot files open and locked until its stdin closes.
HOLDER = (
    "import fcntl, sys\n"
    "handles = [open(path, 'a') for path in sys.argv[1:]]\n"
    "for handle in handles:\n"
    "    fcntl.lockf(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
    "print('held', flush=True)\n"
    "sys.stdin.read()\n"
)


def _hold(slots: Path, *numbers: int) -> subprocess.Popen[str]:
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, *(str(slots / str(n)) for n in numbers)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None
    assert holder.stdout.readline() == "held\n"
    return holder


def _pytest(tmp_path: Path, slots: Path, **env: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "test_w.py").write_text(
        "import os\n\n"
        "def test_worker():\n"
        "    print('worker=' + os.environ.get('PYTEST_XDIST_WORKER', '<unset>'))\n"
    )
    environ = {k: v for k, v in os.environ.items() if k != "PYTEST_XDIST_WORKER"}
    environ.update(
        PYTHONPATH=str(PLUGINS), MUTMUT_WORKER_SLOT_DIR=str(slots), MUTMUT_MAX_CHILDREN="3", **env
    )
    command = [sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:randomly"]
    command += ["-p", "no:cacheprovider", "-p", "mutmut_worker_slot", "test_w.py"]
    return subprocess.run(
        command, cwd=tmp_path, env=environ, capture_output=True, text=True, check=False
    )


def test_a_mutant_child_takes_the_lowest_slot_no_other_child_holds(tmp_path: Path) -> None:
    slots = tmp_path / "slots"
    slots.mkdir()
    holder = _hold(slots, 0, 1)
    try:
        run = _pytest(tmp_path, slots, MUTANT_UNDER_TEST=MUTANT)
    finally:
        holder.communicate("")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "worker=gw2" in run.stdout


def test_a_childs_worker_id_counts_up_from_the_id_its_lane_was_given(tmp_path: Path) -> None:
    """Every lane's children were gw0 and gw1, so two lanes emptied each other's databases mid-test."""
    slots = tmp_path / "slots"
    slots.mkdir()
    holder = _hold(slots, 0)
    try:
        run = _pytest(tmp_path, slots, MUTANT_UNDER_TEST=MUTANT, PYTEST_XDIST_WORKER="gw5")
    finally:
        holder.communicate("")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "worker=gw6" in run.stdout


def test_a_mutant_child_with_every_slot_held_stops_instead_of_sharing(tmp_path: Path) -> None:
    slots = tmp_path / "slots"
    slots.mkdir()
    holder = _hold(slots, 0, 1, 2)
    try:
        run = _pytest(tmp_path, slots, MUTANT_UNDER_TEST=MUTANT)
    finally:
        holder.communicate("")
    assert run.returncode != 0
    assert "all 3 worker slots" in run.stdout + run.stderr


def test_a_run_that_is_not_a_mutant_child_keeps_no_worker_id(tmp_path: Path) -> None:
    slots = tmp_path / "slots"
    slots.mkdir()
    run = _pytest(tmp_path, slots, MUTANT_UNDER_TEST="stats")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "worker=<unset>" in run.stdout
    assert not any(slots.iterdir())
