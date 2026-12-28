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
    # A contract module costing ~720 s: 100 mutants behind 8 contract files.
    heavy = _work(100, CONTRACTS)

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

    def slow_copy(_requests: list[mutation.ModuleRequest], _workdir: Path) -> None:
        clock[0] += 200

    def fake_mutmut(
        _requests: list[mutation.ModuleRequest], _venv: Path, _workdir: Path, deadline: float
    ) -> tuple[int, str]:
        remaining.append(deadline - clock[0])
        return mutation.MUTMUT_TIMED_OUT, ""

    monkeypatch.setenv(mutation.MUTMUT_CAP_ENV, "300")
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(mutation, "copy_workdir", slow_copy)
    monkeypatch.setattr(mutation, "configure_mutmut", lambda _requests, _workdir: None)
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
    capped = mutation.ModuleWork("app/x.py", (), "[[1,9]]", 9, scope="[[1,3]]", part=1, parts=3)
    survived = mutation.ModuleWork("app/x.py", (), "[[1,9]]", 9, scope="[[4,6]]", part=2, parts=3)
    clean = mutation.ModuleWork("app/x.py", (), "[[1,9]]", 9, scope="[[7,9]]", part=3, parts=3)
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

    mutation.write_history(runs, verdicts, durations)

    assert json.loads(durations.read_text()) == {survived.label: 250.0, clean.label: 300.0}


def _recorded(tmp_path: Path, *ran: tuple[mutation.ModuleWork, str]) -> dict[str, object]:
    """Return the proofs a shard writes when each of these pieces ended with this status."""
    durations = tmp_path / f"shard{mutation_report.DURATIONS_SUFFIX}"
    mutation.write_history(
        [mutation.ModuleRun(work, exit_code=0, seconds=300.0) for work, _ in ran],
        [
            mutation_report.ModuleVerdict(work.module, status, f"apps/api/{work.module}")
            for work, status in ran
        ],
        durations,
    )
    proofs: dict[str, object] = json.loads(
        (tmp_path / f"shard{mutation.PROOFS_SUFFIX}").read_text()
    )
    return proofs


def test_pieces_of_one_module_in_one_shard_each_record_their_own_lines(tmp_path: Path) -> None:
    whole = mutation.ModuleWork("app/x.py", (), "[[1,9]]", 9)
    first, second = (
        dataclasses.replace(whole, scope=scope, part=part, parts=2)
        for part, scope in ((1, "[[1,3]]"), (2, "[[4,9]]"))
    )

    proofs = _recorded(tmp_path, (first, "pass"), (second, "pass"))

    key = whole.proof_key()
    assert proofs == {
        "app/x.py": [
            {"key": key, "judged": [[1, 9]], "lines": [[1, 3]]},
            {"key": key, "judged": [[1, 9]], "lines": [[4, 9]]},
        ]
    }


@pytest.mark.parametrize("status", [s for s in mutation.Status if s != mutation.Status.PASS])
def test_a_piece_that_did_not_pass_proves_no_line(tmp_path: Path, status: str) -> None:
    piece = mutation.ModuleWork("app/x.py", (), "[[1,9]]", 9, scope="[[1,3]]", part=1, parts=3)

    assert _recorded(tmp_path, (piece, status)) == {}


def test_the_lines_left_of_a_module_do_not_measure_the_whole_of_it(tmp_path: Path) -> None:
    """Its seconds would otherwise plan the module at a fraction of its cost once its tests change."""
    rest = mutation.ModuleWork("app/x.py", (), "[[1,9]]", 2, scope="[[8,9]]", is_rest=True)

    proofs = _recorded(tmp_path, (rest, "pass"))

    assert json.loads((tmp_path / f"shard{mutation_report.DURATIONS_SUFFIX}").read_text()) == {}
    assert proofs == {
        "app/x.py": [{"key": rest.proof_key(), "judged": [[1, 9]], "lines": [[8, 9]]}]
    }


def _capped_part_bounds(tmp_path: Path, derived_cap: int | None) -> object:
    part = mutation.ModuleWork("app/x.py", (), "[[1,9]]", 300, scope="[[1,3]]", part=1, parts=8)
    run = mutation.ModuleRun(part, exit_code=1, seconds=1080.4, derived_cap=derived_cap)
    verdict = mutation_report.ModuleVerdict(
        module="app/x.py", status=mutation.Status.TIMED_OUT, path="apps/api/app/x.py"
    )
    durations = tmp_path / f"shard{mutation_report.DURATIONS_SUFFIX}"
    mutation.write_history([run], [verdict], durations)
    return json.loads((tmp_path / f"shard{mutation.LOWER_BOUNDS_SUFFIX}").read_text())


def test_a_part_stopped_at_its_own_cap_records_the_cap_as_a_lower_bound(tmp_path: Path) -> None:
    """#2232: postgresql.py part 1/8 hit its 1075 s cap, and the next plan packed it the same way."""
    bounds = _capped_part_bounds(tmp_path, derived_cap=1075)

    assert bounds == {"app/x.py (part 1/8)": {"seconds": 1075, "mutants": 300}}


def test_a_run_that_graded_nothing_keeps_an_earlier_floor(tmp_path: Path) -> None:
    """Review on #2254: a clean-test ERROR wrote its short seconds and replaced a timeout's floor."""
    capped = mutation.ModuleWork("app/x.py", (), "[[1,9]]", 300, scope="[[1,3]]", part=1, parts=8)
    errored = mutation.ModuleWork("app/x.py", (), "[[1,9]]", 300)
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
        mutation.write_history([run], [verdict], shard / mutation.DURATIONS_FILE)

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
