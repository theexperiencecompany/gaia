"""`mutation.py local` refuses to start while another local run owns this checkout's logs.

Each local run clears verify-logs/mutation before it starts. A second run started
beside the first wiped the first's module logs and verdict records mid-run, and the
first then crashed reading a module output that no longer existed.
"""

from __future__ import annotations

import fcntl
from pathlib import Path
import subprocess
import sys

import mutation
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
MUTATION_PY = REPO_ROOT / "scripts" / "ci" / "mutation.py"
LOCAL_LOG_DIR = REPO_ROOT / "verify-logs" / "mutation"
LOCK = REPO_ROOT / "verify-logs" / "mutation.lock"


def test_a_second_local_run_leaves_the_running_ones_logs_alone() -> None:
    LOCAL_LOG_DIR.mkdir(parents=True, exist_ok=True)
    running_log = LOCAL_LOG_DIR / "test_mutation_local.sentinel.log"
    running_log.write_text("a module the first run is still mutating\n")
    try:
        with LOCK.open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            second = subprocess.run(
                [sys.executable, str(MUTATION_PY), "local", "app/does_not_exist.py"],
                capture_output=True,
                text=True,
                check=False,
                cwd=REPO_ROOT,
            )
        assert second.returncode == 2, second.stdout + second.stderr
        assert "another `mutation.py local` run" in second.stderr
        assert running_log.read_text() == "a module the first run is still mutating\n"
    finally:
        running_log.unlink(missing_ok=True)


@pytest.mark.parametrize(
    "path",
    [
        "scripts/provision_daily_briefings.py",
        "apps/api/scripts/provision_daily_briefings.py",
        "app/main.py",
        "app/services/__init__.py",
    ],
)
def test_a_module_ci_never_mutates_is_refused_before_anything_runs(path: str) -> None:
    LOCAL_LOG_DIR.mkdir(parents=True, exist_ok=True)
    earlier_log = LOCAL_LOG_DIR / "test_mutation_local.earlier.log"
    earlier_log.write_text("an earlier run's log\n")
    try:
        refused = subprocess.run(
            [sys.executable, str(MUTATION_PY), "local", path],
            capture_output=True,
            text=True,
            check=False,
            cwd=REPO_ROOT,
        )
        assert refused.returncode == 2, refused.stdout + refused.stderr
        assert f"apps/api/{path.removeprefix('apps/api/')}" in refused.stderr
        assert "CI only mutates modules under apps/api/app/" in refused.stderr
        assert "has no test file" not in refused.stdout + refused.stderr
        assert earlier_log.read_text() == "an earlier run's log\n"
    finally:
        earlier_log.unlink(missing_ok=True)


def _module(name: str, testfile: str) -> mutation.ModuleWork:
    return mutation.ModuleWork(module=name, testfiles=(testfile,), ranges="[[1,1]]", mutants=1)


def test_modules_that_map_contract_tests_share_one_lane() -> None:
    """Two contract-mapped modules run side by side emptied each other's Postgres tables mid-test."""
    unit_a = _module("app/a.py", "tests/unit/test_a.py")
    unit_b = _module("app/b.py", "tests/unit/test_b.py")
    contract_c = _module("app/c.py", "tests/contracts/postgres/test_c.py")
    contract_d = _module("app/d.py", "tests/contracts/postgres/test_d.py")

    lanes = mutation.local_lanes([contract_c, unit_a, contract_d, unit_b])

    assert lanes == [[contract_c, contract_d], [unit_a], [unit_b]]


def test_services_modules_spread_over_lanes_that_each_have_their_own_worker() -> None:
    """191 contract-mapped modules ran one after another in a single lane: hours on one core."""
    contracts = [
        _module(f"app/c{i}.py", f"tests/contracts/postgres/test_c{i}.py") for i in range(5)
    ]
    unit = _module("app/u.py", "tests/unit/test_u.py")

    lanes = mutation.local_lanes([*contracts, unit], services_lanes=2)

    assert lanes == [
        [contracts[0], contracts[2], contracts[4]],
        [contracts[1], contracts[3]],
        [unit],
    ]


def test_no_two_services_lanes_mutant_children_share_a_worker_id() -> None:
    """A lane's children take the ids from its own upwards, and test-services.sh makes gw0 to gw15."""
    for lanes, workers in ((1, 40), (2, 6), (3, 9), (7, 2)):
        children = mutation.local_services_children(lanes, workers)
        first = [int(mutation.local_services_worker(i, children)[2:]) for i in range(lanes)]
        ids = [start + slot for start in first for slot in range(children)]

        assert len(set(ids)) == lanes * children
        assert min(ids) == 1
        assert max(ids) <= 15


GIB = 1024**3


@pytest.mark.parametrize(
    ("lanes", "budget", "ram", "expected"),
    [
        (1, 13, 64 * GIB, (1, 13)),
        (400, 13, 64 * GIB, (6, 2)),
        (400, 13, 8 * GIB, (4, 3)),
        (3, 13, 64 * GIB, (3, 4)),
        (400, 1, 64 * GIB, (1, 1)),
    ],
)
def test_a_wide_run_spreads_the_budget_over_lanes_within_memory(
    lanes: int, budget: int, ram: int, expected: tuple[int, int]
) -> None:
    """A 477-module run used to start 4 modules at a time, each with idle workers through its serial startup."""
    assert mutation.local_parallelism(lanes, budget, ram) == expected
