"""A module's mutmut cap and the shard's deadline (scripts/ci/mutation.py).

On PR #1799 two contract-mapped modules (repositories/conversations.py,
conversation/mongo_log.py) needed ~14-16 minutes of serial mutants and hit a
fixed 720 s cap at 452/519 and 383/521 graded, so a correct suite got no
verdict. Meanwhile a 54-module shard ran past the step timeout and was killed
with every module after the cut unreported. Nothing here runs mutmut; one test
runs a memory hog under the per-process cap a shard puts on mutmut.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
from pathlib import Path
import resource
import subprocess
import sys
import time

from lib import mutation_report
import mutation
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
CONTRACTS = tuple(f"tests/contracts/test_log{n}.py" for n in range(8))
GIB = 1 << 30


def _work(
    mutants: int, testfiles: tuple[str, ...] = ("tests/unit/test_x.py",)
) -> mutation.ModuleWork:
    return mutation.ModuleWork(
        module="app/x.py", testfiles=testfiles, ranges="[[1,9]]", mutants=mutants
    )


def test_a_heavy_contract_module_gets_a_cap_above_the_old_fixed_one() -> None:
    # mongo_log.py's shape on #1799: 431 estimated mutants, 8 contract files.
    heavy = _work(431, CONTRACTS)

    assert heavy.mutmut_cap > 720
    assert heavy.mutmut_cap > heavy.cost


def test_a_light_module_keeps_the_floor() -> None:
    assert _work(10).mutmut_cap == mutation.MUTMUT_CAP_FLOOR_SECONDS


def test_no_cap_outlasts_what_the_deadline_leaves_after_wrap_up() -> None:
    # Bounded by the deadline, not the budget: a module costed under the budget
    # may still run longer (comms_runner.py: 26 s estimated, 561 s measured).
    assert _work(100_000, CONTRACTS).mutmut_cap == (
        mutation.SHARD_DEADLINE_SECONDS - mutation.MODULE_WRAPUP_SECONDS
    )


def test_the_cap_shrinks_to_what_the_deadline_leaves() -> None:
    seconds_left = mutation.MODULE_WRAPUP_SECONDS + 300

    assert mutation.module_cap(_work(431, CONTRACTS), seconds_left) == 300


def test_a_module_the_deadline_has_no_room_for_is_not_started(tmp_path: Path) -> None:
    run = mutation.run_module(
        _work(10), tmp_path / "shard.log", {}, deadline=time.monotonic(), cap=None
    )

    assert run.not_started
    assert run.exit_code == mutation.MUTMUT_TIMED_OUT
    # It never reached the log, so nothing pretends it ran.
    assert not (tmp_path / "shard.log").exists()


def test_preparation_time_comes_out_of_mutmuts_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # run_module kills the module at cap + wrap-up from launch, and mutmut runs in
    # its own session: a cap counted from mutmut's launch outlived that kill.
    clock = [1000.0]
    remaining: list[float] = []

    def slow_copy(_request: mutation.ModuleRequest, _workdir: Path) -> None:
        clock[0] += 200

    def fake_mutmut(
        _request: mutation.ModuleRequest, _venv: Path, _workdir: Path, deadline: float
    ) -> tuple[int, str]:
        remaining.append(deadline - clock[0])
        return mutation.MUTMUT_TIMED_OUT, ""

    monkeypatch.setenv(mutation.MUTMUT_CAP_ENV, "300")
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(mutation, "copy_workdir", slow_copy)
    monkeypatch.setattr(mutation, "configure_mutmut", lambda _request, _workdir: None)
    monkeypatch.setattr(mutation, "run_mutmut", fake_mutmut)

    request = mutation.ModuleRequest(
        module="app/x.py", testfiles=("tests/unit/test_x.py",), ranges="", scope=""
    )
    outcome = mutation.mutate(request, tmp_path / "python", tmp_path / "work")

    assert remaining == [100]
    assert outcome.status is mutation.Status.TIMED_OUT


def test_the_shard_deadline_ends_before_the_step_timeout() -> None:
    # Past the step timeout the runner kills the shard and every verdict after
    # the cut is lost; the deadline must leave room for the tail and the report.
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text())
    step = next(
        s
        for s in workflow["jobs"]["test-mutation"]["steps"]
        if s.get("run") == "python3 scripts/ci/mutation.py shard"
    )
    assert step["timeout-minutes"] * 60 > mutation.SHARD_DEADLINE_SECONDS


def test_mutmut_and_its_workers_split_the_memory_share(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mutation, "memory_available", lambda: 16 * GIB)

    assert mutation.mutant_memory_cap(2) == int(16 * GIB * mutation.MUTANT_MEMORY_SHARE / 3)


def test_a_mutant_that_outgrows_the_cap_gets_memory_error_not_the_oom_killer() -> None:
    # A sys.platform branch, not a skipif mark: mypy only drops Linux-only prlimit under one.
    if sys.platform != "linux":
        pytest.skip("RLIMIT_DATA is enforced on Linux only")
    else:
        # conversation/step.py on #1799: one looping mutant took a runner from 1.1 GB to 8 GB
        # in 50 s, and the OOM killer took the whole VM ("the runner received a shutdown
        # signal"). The hog waits for stdin so the cap is on before it allocates.
        hog = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys\nsys.stdin.read()\nchunks = []\n"
                "while True: chunks.append(bytearray(1 << 26))",
            ],
            stdin=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            resource.prlimit(hog.pid, resource.RLIMIT_DATA, (GIB, GIB))
            _, stderr = hog.communicate(input=b"", timeout=60)
        finally:
            hog.kill()
            hog.wait()

        assert hog.returncode == 1
        assert b"MemoryError" in stderr


def test_a_measured_module_is_capped_from_its_measured_cost() -> None:
    measured = dataclasses.replace(_work(10), measured=400.0)

    assert measured.cost == 400.0
    assert measured.mutmut_cap == 1200
    assert mutation.ModuleWork.from_group(measured.to_group()) == measured


def test_mutant_children_never_outnumber_the_isolated_redis_dbs() -> None:
    # Worker k and k + block size share a Redis DB, and a child's teardown flushes it.
    spec = importlib.util.spec_from_file_location(
        "redis_dbs", REPO_ROOT / mutation.REDIS_DBS_MODULE
    )
    assert spec is not None and spec.loader is not None
    redis_dbs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(redis_dbs)
    block = redis_dbs.DB_BLOCK_SIZE

    assert mutation.isolated_children("64", 4) == str(block)
    assert mutation.isolated_children(None, 100) == str(block)
    assert mutation.isolated_children("3", 100) == "3"


def test_every_worker_up_to_the_cap_gets_its_own_redis_db_even_on_a_pinned_url() -> None:
    """Regression: a URL pinned to /20 sent workers 12 and 20 both to DB 8."""
    spec = importlib.util.spec_from_file_location(
        "redis_dbs", REPO_ROOT / mutation.REDIS_DBS_MODULE
    )
    assert spec is not None and spec.loader is not None
    redis_dbs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(redis_dbs)

    for pinned in (0, 1, 7, 8, 20, 31, 40):
        dbs = {redis_dbs.worker_db(pinned, worker) for worker in range(redis_dbs.DB_BLOCK_SIZE)}
        assert len(dbs) == redis_dbs.DB_BLOCK_SIZE, pinned
        assert 0 not in dbs, pinned


def test_a_part_stopped_at_its_cap_leaves_no_duration_behind(tmp_path: Path) -> None:
    """Regression: capped parts (exit 1, like survivors) still summed into the module's cost."""
    capped = mutation.ModuleWork("app/x.py", (), "1-9", 9, scope="1-3", part=1, parts=3)
    survived = mutation.ModuleWork("app/x.py", (), "1-9", 9, scope="4-6", part=2, parts=3)
    clean = mutation.ModuleWork("app/x.py", (), "1-9", 9, scope="7-9", part=3, parts=3)
    runs = [
        mutation.ModuleRun(capped, exit_code=1, seconds=2.0),
        mutation.ModuleRun(survived, exit_code=1, seconds=250.0),
        mutation.ModuleRun(clean, exit_code=0, seconds=300.0),
    ]
    verdicts = [
        mutation_report.ModuleVerdict(module="app/x.py", status=status, path="apps/api/app/x.py")
        for status in (mutation.Status.TIMED_OUT, mutation.Status.SURVIVORS, mutation.Status.PASS)
    ]
    durations = tmp_path / f"shard{mutation_report.DURATIONS_SUFFIX}"

    mutation.write_history([capped, survived, clean], runs, verdicts, durations)

    assert json.loads(durations.read_text()) == {survived.label: 250.0, clean.label: 300.0}


def _capped_part_bounds(tmp_path: Path, derived_cap: int | None) -> object:
    part = mutation.ModuleWork("app/x.py", (), "1-9", 300, scope="1-3", part=1, parts=8)
    run = mutation.ModuleRun(part, exit_code=1, seconds=1080.4, derived_cap=derived_cap)
    verdict = mutation_report.ModuleVerdict(
        module="app/x.py", status=mutation.Status.TIMED_OUT, path="apps/api/app/x.py"
    )
    durations = tmp_path / f"shard{mutation_report.DURATIONS_SUFFIX}"
    mutation.write_history([part], [run], [verdict], durations)
    return json.loads((tmp_path / f"shard{mutation.LOWER_BOUNDS_SUFFIX}").read_text())


def test_a_part_stopped_at_its_own_cap_records_the_cap_as_a_lower_bound(tmp_path: Path) -> None:
    """#2232: postgresql.py part 1/8 hit its 1075 s cap, and the next plan packed it the same way."""
    bounds = _capped_part_bounds(tmp_path, derived_cap=1075)

    assert bounds == {"app/x.py (part 1/8)": {"seconds": 1075, "mutants": 300}}


def test_a_run_that_graded_nothing_keeps_an_earlier_floor(tmp_path: Path) -> None:
    """Review on #2254: a clean-test ERROR wrote its short seconds and replaced a timeout's floor."""
    capped = mutation.ModuleWork("app/x.py", (), "1-9", 300, scope="1-3", part=1, parts=8)
    errored = mutation.ModuleWork("app/x.py", (), "1-9", 300)
    for run_id, work, status, cap in (
        ("101", capped, mutation.Status.TIMED_OUT, 1075),
        ("205", errored, mutation.Status.ERROR, None),
    ):
        shard = tmp_path / run_id / "mutation-durations-0"
        shard.mkdir(parents=True)
        verdict = mutation_report.ModuleVerdict(
            module="app/x.py", status=status, path="apps/api/app/x.py"
        )
        run = mutation.ModuleRun(work, exit_code=1, seconds=4.0, derived_cap=cap)
        mutation.write_history([work], [run], [verdict], shard / mutation.DURATIONS_FILE)

    assert mutation.measured_durations(tmp_path) == {}
    floor = (1075 - mutation.MODULE_OVERHEAD_SECONDS) / 300
    assert mutation.floor_rates(tmp_path) == {"app/x.py": floor}


def test_a_part_stopped_at_the_operators_cap_records_no_bound(tmp_path: Path) -> None:
    # A short MUTMUT_CAP_SECONDS is what the operator allowed, not what the part costs.
    assert _capped_part_bounds(tmp_path, derived_cap=None) == {}


def test_a_module_is_never_cut_into_more_parts_than_the_cap() -> None:
    # Regression: every part pays the setup again, so a measured split cut finer each run
    # (todos.py: 49 parts, then 174) on #2232.
    lines = tuple((line, 10) for line in range(1, 101))
    measured = dataclasses.replace(_work(1000), mutant_lines=lines, measured=100_000.0)

    parts = mutation.split(measured)

    assert 1 < len(parts) <= mutation.MAX_PARTS
    assert sum(part.mutants for part in parts) == 1000
