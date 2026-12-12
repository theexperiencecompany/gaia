"""The mutation gate's matrix planner (scripts/ci/mutation.py plan).

The planner decides how many shards the lane fans out to and what each one
mutates. Both answers are invisible from the lane's own output: an empty
matrix is indistinguishable from a clean run, and a skipped lane counts as a
pass in the quality gate — so a regression here reads as green rather than as
broken, the exact failure mode the gate exists to prevent.

Driven as a real script against stubbed externals: the harness copies
`mutation.py` into a throwaway tree next to a fake ``changes.sh`` (which names
the changed Python files) and a fake ``lib/mutation_matrix.py`` (which prints
the module list). The script's own `matrix` subcommand — the diff filtering
between those two — runs for real. Nothing here runs mutmut.
"""

from collections.abc import Callable
import importlib.util
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import ClassVar

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
PLAN_SCRIPT = REPO_ROOT / "scripts" / "ci" / "mutation.py"
REPORT_LIB = REPO_ROOT / "scripts" / "ci" / "lib" / "mutation_report.py"
RUNNER_HOST_LIB = REPO_ROOT / "scripts" / "ci" / "lib" / "runner_host.py"


# Read out of the script under test rather than mirrored here. A hand-copied
# constant drifts the moment the real one is retuned, and the failure lands on
# whoever changed the script rather than on this file — so parse it instead.
# The packing it drives is what keeps a huge diff producing a matrix at all,
# rather than blowing GitHub's 256-job hard limit and yielding none — and a lane
# with no matrix is a lane that counts as a pass.
def _constant(name: str) -> float:
    source = PLAN_SCRIPT.read_text()
    match = re.search(rf"^{name} = ([\d.]+)$", source, re.MULTILINE)
    assert match, f"{name} not found in mutation.py — did the plan script change shape?"
    return float(match.group(1))


MAX_SHARDS = int(_constant("MAX_SHARDS"))
MUTATION_WAVE = int(_constant("MUTATION_WAVE"))
SHARD_BUDGET_SECONDS = _constant("SHARD_BUDGET_SECONDS")
UNIT_RATE = _constant("UNIT_SECONDS_PER_MUTANT")
OVERHEAD = _constant("MODULE_OVERHEAD_SECONDS")

# Heavy enough that the whole diff needs more than MAX_SHARDS budgets, so the
# bound is what decides the count. Equal costs pack evenly, the first shards
# taking the ceiling of the split.
HUGE_DIFF_MODULES = 430
HUGE_DIFF_MUTANTS = 2000
FIRST_SHARD_SIZE = -(-HUGE_DIFF_MODULES // MAX_SHARDS)
# Mutants that make a module cost over half the budget, so no two share a shard.
OVER_HALF_A_BUDGET = int((SHARD_BUDGET_SECONDS / 2 - OVERHEAD) / UNIT_RATE) + 1


def _install(scripts: Path) -> None:
    """Copy the script under test plus the lib it sources into the sandbox."""
    shutil.copy(PLAN_SCRIPT, scripts / "mutation.py")
    lib = scripts / "lib"
    lib.mkdir(exist_ok=True)
    shutil.copy(REPORT_LIB, lib / "mutation_report.py")
    shutil.copy(RUNNER_HOST_LIB, lib / "runner_host.py")


def _stub_changes(scripts: Path, changed: list[str]) -> None:
    """`changes.sh files py` — the changed-file list `matrix` filters."""
    stub = scripts / "changes.sh"
    stub.write_text("#!/usr/bin/env bash\n" + "".join(f"echo {p}\n" for p in changed))
    stub.chmod(0o755)


def _stub_detector(scripts: Path, body: str) -> None:
    """`lib/mutation_matrix.py` — the AST detector `matrix` pipes modules into."""
    stub = scripts / "lib" / "mutation_matrix.py"
    stub.write_text(body)
    stub.chmod(0o755)


PlanRun = Callable[..., tuple[subprocess.CompletedProcess[str], dict[str, str]]]


@pytest.fixture
def harness(tmp_path: Path) -> PlanRun:
    """Run `mutation.py plan` against a stubbed matrix, returning its outputs."""
    scripts = tmp_path / "scripts" / "ci"
    scripts.mkdir(parents=True)
    _install(scripts)
    github_output = tmp_path / "github_output"
    github_output.touch()

    def run(
        matrix: list[dict[str, object]],
        measured: dict[str, dict[str, float]] | None = None,
        proofs: dict[str, dict[str, str]] | None = None,
        bounds: dict[str, dict[str, dict[str, float]]] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
        # measured: run id -> {module: seconds}, as `history` lands earlier runs' shards.
        # proofs: run id -> {module: proof key}, the clean modules those shards proved.
        history = tmp_path / "history"
        shutil.rmtree(history, ignore_errors=True)
        for run_id, durations in (measured or {}).items():
            shard = history / run_id / "mutation-durations-0"
            shard.mkdir(parents=True)
            (shard / "shard.durations.json").write_text(json.dumps(durations))
        for run_id, proven in (proofs or {}).items():
            shard = history / run_id / "mutation-durations-1"
            shard.mkdir(parents=True)
            (shard / "shard.proofs.json").write_text(json.dumps(proven))
        # bounds: run id -> {label: {seconds, mutants}}, the runs those shards stopped at their cap.
        for run_id, bounded in (bounds or {}).items():
            shard = history / run_id / "mutation-durations-2"
            shard.mkdir(parents=True)
            (shard / "shard.lower-bounds.json").write_text(json.dumps(bounded))
        # The changed-file list the real `matrix` filtering runs over: every
        # module in the fixture, under the apps/api/app/ prefix it selects on.
        _stub_changes(
            scripts,
            [f"apps/api/{entry['module']}" for entry in matrix] or ["libs/shared/py/x.py"],
        )
        _stub_detector(
            scripts,
            f"import sys\nsys.stdin.read()\nprint({json.dumps(json.dumps(matrix))})\n",
        )
        process = subprocess.run(
            [sys.executable, str(scripts / "mutation.py"), "plan"],
            capture_output=True,
            text=True,
            check=False,
            env={
                "PATH": "/usr/bin:/bin",
                "GITHUB_OUTPUT": str(github_output),
                "MUTATION_HISTORY_DIR": str(history),
                "MUTATION_PROOFS_OUT": str(tmp_path / "carried.proofs.json"),
                "MUTATION_PLAN_OUT": str(tmp_path / "mutation-plan.json"),
            },
        )
        outputs = dict(
            line.split("=", 1) for line in github_output.read_text().splitlines() if "=" in line
        )
        plan_file = tmp_path / "mutation-plan.json"
        if plan_file.exists():
            outputs[PLAN_FILE] = plan_file.read_text()
        return process, outputs

    return run


PLAN_FILE = "<plan file>"


def _entry(
    module: str, testfiles: list[str], changed_lines: list[int], mutants: int = 1
) -> dict[str, object]:
    # Every mutant on one line, as the detector would put it: a module no split can cut.
    return {
        "module": module,
        "testfiles": testfiles,
        "changed_lines": changed_lines,
        "mutants": mutants,
        "mutant_lines": [[changed_lines[0], mutants]] if changed_lines and mutants else [],
    }


def _matrix(outputs: dict[str, str]) -> list[dict[str, str]]:
    """Return each shard as the job sees it: its label, its pool from shard_defs, its group from the plan."""
    defs = json.loads(outputs["shard_defs"])
    groups = json.loads(outputs[PLAN_FILE])
    return [
        {"label": label, **defs[label], "group": groups[label]}
        for label in json.loads(outputs["shards"])
    ]


def _groups(outputs: dict[str, str]) -> list[list[dict[str, str]]]:
    """Return the modules each shard carries, unpacked from the matrix."""
    return [json.loads(item["group"]) for item in _matrix(outputs)]


def test_the_matrix_value_is_the_label_alone(harness: PlanRun) -> None:
    # Any other key would be appended to the job name, and an object value is
    # what made a skipped job render `${{ matrix.label }}` literally.
    _, outputs = harness(
        [
            _entry("app/a.py", ["tests/unit/test_a.py"], [1], mutants=OVER_HALF_A_BUDGET),
            _entry("app/b.py", ["tests/unit/test_b.py"], [1], mutants=OVER_HALF_A_BUDGET),
        ]
    )

    assert json.loads(outputs["shards"]) == ["app/a.py", "app/b.py"]
    assert set(json.loads(outputs["shard_defs"])) == {"app/a.py", "app/b.py"}


def test_the_job_outputs_carry_no_module_lists(harness: PlanRun) -> None:
    # GitHub fails a job whose outputs pass 1 MB; a 49-part split's groups did (run 48957864507).
    _, outputs = harness(
        [_entry("app/a.py", [f"tests/unit/test_{n}.py" for n in range(40)], [1], mutants=1)]
    )

    assert json.loads(outputs["shard_defs"]) == {"app/a.py": {"pool": "unit"}}
    assert "tests/unit/test_39.py" not in outputs["shards"] + outputs["shard_defs"]


def test_modules_that_cannot_share_a_budget_get_a_shard_each(harness: PlanRun) -> None:
    process, outputs = harness(
        [
            _entry("app/a.py", ["tests/unit/test_a.py"], [1, 2], mutants=OVER_HALF_A_BUDGET),
            _entry("app/b.py", ["tests/unit/test_b.py"], [7], mutants=OVER_HALF_A_BUDGET),
        ]
    )

    assert process.returncode == 0, process.stderr
    assert outputs["count"] == "2"
    assert [group[0]["module"] for group in _groups(outputs)] == ["app/a.py", "app/b.py"]


def test_a_lone_module_names_its_own_check(harness: PlanRun) -> None:
    # The label is the check name in the PR's list; a reader picks the failing
    # module out of it without opening anything.
    _, outputs = harness([_entry("app/a.py", ["tests/unit/test_a.py"], [1])])

    assert [item["label"] for item in _matrix(outputs)] == ["app/a.py"]


def test_list_arguments_are_emitted_as_json_strings(harness: PlanRun) -> None:
    # A GitHub matrix value cannot hold nested JSON, and mutation.py parses
    # both lists back from exactly this string form.
    _, outputs = harness([_entry("app/a.py", ["tests/unit/test_a.py"], [4, 5])])

    entry = _groups(outputs)[0][0]
    assert entry["testfiles"] == '["tests/unit/test_a.py"]'
    assert entry["ranges"] == "[4,5]"


def test_a_module_with_several_test_files_keeps_all_of_them(harness: PlanRun) -> None:
    _, outputs = harness(
        [_entry("app/a.py", ["tests/unit/test_a.py", "tests/unit/test_b.py"], [1])]
    )

    entry = _groups(outputs)[0][0]
    # Compact separators, asserted on a multi-element list because a
    # single-element one renders identically either way.
    assert entry["testfiles"] == '["tests/unit/test_a.py","tests/unit/test_b.py"]'


def test_no_changed_modules_yields_an_empty_matrix_and_a_zero_count(harness: PlanRun) -> None:
    # count is what the lane's `if:` reads to skip the matrix job entirely —
    # an empty matrix with a non-zero count would start a shard with nothing
    # to mutate and report it as a pass.
    process, outputs = harness([])

    assert process.returncode == 0, process.stderr
    assert outputs["count"] == "0"
    assert _matrix(outputs) == []


class TestPackingAHugeDiff:
    """A diff too costly for MAX_SHARDS budgets still gets MAX_SHARDS shards, no more.

    GitHub refuses a matrix larger than 256 jobs outright, and the lane would
    then produce NO matrix — which the gate reads as a skip, and a skipped
    lane counts as a pass. A 430-module PR is what found this.
    """

    @staticmethod
    def _many(count: int) -> list[dict[str, object]]:
        return [
            _entry(f"app/m{i}.py", [f"tests/unit/test_m{i}.py"], [i], mutants=HUGE_DIFF_MUTANTS)
            for i in range(count)
        ]

    def test_the_matrix_never_exceeds_the_job_limit(self, harness: PlanRun) -> None:
        process, outputs = harness(self._many(HUGE_DIFF_MODULES))

        assert process.returncode == 0, process.stderr
        assert int(outputs["count"]) == MAX_SHARDS

    def test_every_module_still_runs_exactly_once(self, harness: PlanRun) -> None:
        # Packing must not drop a module: a silently unmutated module is a
        # false green, which is worse than a lane that fails.
        _, outputs = harness(self._many(HUGE_DIFF_MODULES))

        packed = [entry["module"] for group in _groups(outputs) for entry in group]
        assert sorted(packed) == sorted(f"app/m{i}.py" for i in range(HUGE_DIFF_MODULES))
        assert len(packed) == len(set(packed))

    def test_a_packed_shard_says_how_many_it_carries(self, harness: PlanRun) -> None:
        _, outputs = harness(self._many(HUGE_DIFF_MODULES))

        labels = [item["label"] for item in _matrix(outputs)]
        # Every shard says which slice it is and how much it carries, so a red
        # check is locatable without opening it.
        assert labels[0] == f"shard 1/{MAX_SHARDS} ({FIRST_SHARD_SIZE} modules)"
        assert all(
            re.fullmatch(rf"shard \d+/{MAX_SHARDS} \(\d+ modules\)", label) for label in labels
        )


def test_a_cheap_diff_runs_in_one_shard(harness: PlanRun) -> None:
    # Each shard pays a checkout, a uv sync and a runner slot from the org's
    # pool of 20; six one-module shards spent ~6x that setup on ~100 s of mutants.
    _, outputs = harness([_entry(f"app/m{i}.py", [UNIT_TEST], [i]) for i in range(MUTATION_WAVE)])

    assert int(outputs["count"]) == 1
    assert [item["label"] for item in _matrix(outputs)] == [f"shard 1/1 ({MUTATION_WAVE} modules)"]


def test_a_cheap_diff_gets_the_fewest_shards_its_cost_fits(harness: PlanRun) -> None:
    modules = 40
    _, outputs = harness([_entry(f"app/m{i}.py", [UNIT_TEST], [i]) for i in range(modules)])

    per_module = OVERHEAD + UNIT_RATE
    assert int(outputs["count"]) == math.ceil(modules * per_module / SHARD_BUDGET_SECONDS)
    for group in _groups(outputs):
        assert len(group) * per_module <= SHARD_BUDGET_SECONDS


def test_a_costly_diff_gets_as_many_shards_as_it_needs_to_fit_the_budget(
    harness: PlanRun,
) -> None:
    # PR #1799: 222 modules worth ~10,000 s were forced into six shards, and
    # every shard ran past its 28-minute deadline. The count follows the cost,
    # and shards past the wave queue behind max-parallel.
    mutants = int((SHARD_BUDGET_SECONDS / 3 - OVERHEAD) / UNIT_RATE) - 1  # three per shard
    entries = [_entry(f"app/m{i}.py", [UNIT_TEST], [i], mutants=mutants) for i in range(40)]

    process, outputs = harness(entries)

    assert process.returncode == 0, process.stderr
    per_module = OVERHEAD + mutants * UNIT_RATE
    assert MUTATION_WAVE < int(outputs["count"]) <= MAX_SHARDS
    for group in _groups(outputs):
        assert len(group) * per_module <= SHARD_BUDGET_SECONDS
    assert "::warning::" not in process.stdout


def test_a_failing_detector_fails_the_plan(tmp_path: Path) -> None:
    # The detector is what fails loudly when changed app code has no test file
    # anywhere. That failure lands on this job, and the quality gate requires
    # it by name — a plan that swallowed the error would skip the matrix, and a
    # skipped lane counts as a pass.
    scripts = tmp_path / "scripts" / "ci"
    (scripts / "lib").mkdir(parents=True, exist_ok=True)
    _install(scripts)
    _stub_changes(scripts, ["apps/api/app/a.py"])
    _stub_detector(
        scripts,
        "import sys\nsys.stderr.write('no test file for app/a.py')\nraise SystemExit(1)\n",
    )

    process = subprocess.run(
        [sys.executable, str(scripts / "mutation.py"), "plan"],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "GITHUB_OUTPUT": str(tmp_path / "out")},
    )

    assert process.returncode == 1
    # The detector's own line is the whole message: a traceback after it buries it.
    assert "no test file for app/a.py" in process.stderr
    assert "Traceback" not in process.stderr


def test_matrix_only_offers_the_detector_mutatable_app_modules(tmp_path: Path) -> None:
    # `matrix` filters the diff before the detector sees it: only apps/api/app
    # sources, and never the entry points or package files that have nothing
    # meaningful to mutate. Handing those through would fail the detector's
    # "no test file" check on files that were never mutation targets.
    scripts = tmp_path / "scripts" / "ci"
    (scripts / "lib").mkdir(parents=True, exist_ok=True)
    _install(scripts)
    _stub_changes(
        scripts,
        [
            "apps/api/app/services/real.py",
            "apps/api/app/main.py",
            "apps/api/app/worker.py",
            "apps/api/app/services/__init__.py",
            "libs/shared/py/elsewhere.py",
            "scripts/ci/mutation.py",
        ],
    )
    # Echo back exactly what the filter passed in, so the assertion is about
    # the filter and not about the detector.
    _stub_detector(scripts, "import sys\nsys.stdout.write(sys.stdin.read())\n")

    process = subprocess.run(
        [sys.executable, str(scripts / "mutation.py"), "matrix"],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin"},
    )

    assert process.returncode == 0, process.stderr
    assert process.stdout.split() == ["apps/api/app/services/real.py"]


# ---------------------------------------------------------------------------
# Pools — a shard brings up the services only when its tests need them.
#
# The contract tier is in the mapped test set, and it needs live Postgres and
# Redis, which cost setup time and a test-services lane. The planner therefore
# separates the two kinds of module and labels each shard `services` or `unit`;
# the workflow conditions the services steps on that label. Mixing them would
# either start services for a shard that has no use for them or skip every
# contract test in a shard that does.
# ---------------------------------------------------------------------------

CONTRACT_TEST = "tests/contracts/test_repo.py"
UNIT_TEST = "tests/unit/test_thing.py"


def _pools(outputs: dict[str, str]) -> dict[str, list[str]]:
    """Modules by the pool their shard was assigned to."""
    by_pool: dict[str, list[str]] = {}
    for item in _matrix(outputs):
        for entry in json.loads(item["group"]):
            by_pool.setdefault(item["pool"], []).append(entry["module"])
    return by_pool


def test_a_contract_mapped_module_runs_in_the_services_pool(harness: PlanRun) -> None:
    process, outputs = harness(
        [
            _entry("app/db/repositories/users.py", [CONTRACT_TEST], [1]),
            _entry("app/services/plain.py", [UNIT_TEST], [2]),
        ]
    )

    assert process.returncode == 0, process.stderr
    assert _pools(outputs) == {
        "services": ["app/db/repositories/users.py"],
        "unit": ["app/services/plain.py"],
    }


def test_a_module_is_a_services_module_if_any_of_its_tests_is(harness: PlanRun) -> None:
    # The mapping keeps every referencing file, so the common repository module
    # carries a unit file AND a contract file. One contract file is enough: the
    # shard has to run somewhere those tests can connect.
    _, outputs = harness([_entry("app/db/repositories/users.py", [UNIT_TEST, CONTRACT_TEST], [1])])

    assert _pools(outputs) == {"services": ["app/db/repositories/users.py"]}


def test_a_unit_only_plan_stays_entirely_in_the_unit_pool(harness: PlanRun) -> None:
    # The control, and the common case: nothing is routed to the scarce
    # services pool unless it genuinely needs it.
    _, outputs = harness(
        [_entry(f"app/m{i}.py", [f"tests/unit/test_m{i}.py"], [i]) for i in range(3)]
    )

    assert set(_pools(outputs)) == {"unit"}


def test_no_shard_mixes_the_two_pools(harness: PlanRun) -> None:
    # A shard is one job on one runner. A mixed shard would be unrunnable in
    # either pool, which is the bug this split exists to prevent.
    _, outputs = harness(
        [_entry(f"app/repo{i}.py", [CONTRACT_TEST], [i]) for i in range(3)]
        + [_entry(f"app/unit{i}.py", [UNIT_TEST], [i]) for i in range(5)]
    )

    for item in _matrix(outputs):
        tests = {
            file for entry in json.loads(item["group"]) for file in json.loads(entry["testfiles"])
        }
        needs_services = any(test.startswith("tests/contracts/") for test in tests)
        assert needs_services == (item["pool"] == "services"), (
            f"shard {item['label']!r} is on the {item['pool']} pool with tests {sorted(tests)}"
        )


def test_the_two_pools_share_one_shard_budget(harness: PlanRun) -> None:
    # MAX_SHARDS bounds the PLAN, not each pool: two pools helping themselves to
    # MAX_SHARDS each would double it and walk back toward GitHub's job limit.
    _, outputs = harness(
        [_entry(f"app/repo{i}.py", [CONTRACT_TEST], [i], mutants=HEAVY_MUTANTS) for i in range(30)]
        + [_entry(f"app/unit{i}.py", [UNIT_TEST], [i], mutants=HEAVY_MUTANTS) for i in range(30)]
    )

    assert int(outputs["count"]) == MAX_SHARDS
    # And both pools are represented — a budget that starved one of them would
    # leave its modules unmutated.
    assert set(_pools(outputs)) == {"unit", "services"}


def test_the_heavier_pool_gets_the_spare_shards(harness: PlanRun) -> None:
    # Cut back to MAX_SHARDS, every live pool starts at one shard and the rest
    # follow the cost: one repository beside many costly plain modules leaves
    # the services pool one shard and the unit pool the rest.
    _, outputs = harness(
        [_entry("app/repo.py", [CONTRACT_TEST], [1])]
        + [_entry(f"app/unit{i}.py", [UNIT_TEST], [i], mutants=HEAVY_MUTANTS) for i in range(40)]
    )

    shards_per_pool: dict[str, int] = {}
    for item in _matrix(outputs):
        shards_per_pool[item["pool"]] = shards_per_pool.get(item["pool"], 0) + 1
    assert shards_per_pool == {"services": 1, "unit": MAX_SHARDS - 1}


def test_a_services_shard_says_so_in_its_check_name(harness: PlanRun) -> None:
    # The check name is all a reviewer sees in the PR list; a red services
    # shard and a red unit shard are debugged in different places.
    _, outputs = harness([_entry("app/db/repositories/users.py", [CONTRACT_TEST], [1])])

    assert _matrix(outputs)[0]["label"] == "app/db/repositories/users.py (services)"


def test_the_matrix_runs_as_many_shards_at_once_as_the_plan_makes() -> None:
    """More shards than max-parallel queue behind each other; fewer leave runners idle."""
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text())
    assert workflow["jobs"]["test-mutation"]["strategy"]["max-parallel"] == MUTATION_WAVE


def test_a_shard_uploads_only_files_its_own_job_wrote() -> None:
    # The home runner keeps its checkout (clean: false): a shard that failed in
    # setup uploaded the previous job's shard.durations.json as its own.
    steps = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"][
        "test-mutation"
    ]["steps"]
    shard = next(s for s in steps if s.get("run") == "python3 scripts/ci/mutation.py shard")
    uploaded = [
        line.strip()
        for s in steps
        if s.get("uses", "").startswith("actions/upload-artifact@")
        for line in s["with"]["path"].splitlines()
        if line.strip()
    ]

    assert shard["env"]["SHARD_LOG"] == "${{ runner.temp }}/shard.log"
    assert uploaded
    assert all(path.startswith("${{ runner.temp }}/shard.") for path in uploaded)


# ---------------------------------------------------------------------------
# Cost — shards are balanced by estimated work, not by module count.
#
# PR #1799 packed 222 modules six ways by count: shard 3/6 drew 54 modules and
# hit the 30-minute step timeout, while the two services shards each carried a
# ~15-minute module beside thirty others. A module's cost is its estimated
# mutant count times its mapped test files, at the pool's per-test rate.
# ---------------------------------------------------------------------------

HEAVY_MUTANTS = 2000


def _shard_of(outputs: dict[str, str], module: str) -> list[str]:
    """Return the modules sharing a shard with `module`, itself included."""
    for group in _groups(outputs):
        modules = [entry["module"] for entry in group]
        if module in modules:
            return modules
    raise AssertionError(f"{module} is in no shard")


def test_two_heavy_modules_never_share_a_shard(harness: PlanRun) -> None:
    # Round-robin by index put modules 0 and 6 together whatever they weighed.
    entries = [_entry("app/heavy0.py", [UNIT_TEST], [1], mutants=HEAVY_MUTANTS)]
    entries += [_entry(f"app/light{i}.py", [UNIT_TEST], [1]) for i in range(1, 6)]
    entries += [_entry("app/heavy6.py", [UNIT_TEST], [1], mutants=HEAVY_MUTANTS)]
    entries += [_entry(f"app/light{i}.py", [UNIT_TEST], [1]) for i in range(7, 12)]

    _, outputs = harness(entries)

    assert _shard_of(outputs, "app/heavy0.py") == ["app/heavy0.py"]
    assert _shard_of(outputs, "app/heavy6.py") == ["app/heavy6.py"]


def test_a_few_costly_services_modules_get_shards_of_their_own(harness: PlanRun) -> None:
    # Three repository modules each worth ~12 serial minutes outweigh twenty
    # cheap unit modules; by count the services pool got one shard for all three.
    contracts = [f"tests/contracts/test_repo{n}.py" for n in range(8)]
    entries = [_entry(f"app/repo{i}.py", contracts, [1], mutants=500) for i in range(3)]
    entries += [_entry(f"app/unit{i}.py", [UNIT_TEST], [i]) for i in range(20)]

    _, outputs = harness(entries)

    services = [item for item in _matrix(outputs) if item["pool"] == "services"]
    assert len(services) == 3
    # The twenty cheap unit modules fit one budget together.
    assert int(outputs["count"]) == len(services) + 1


def test_a_shard_over_the_budget_is_announced_by_the_plan(harness: PlanRun) -> None:
    contracts = [f"tests/contracts/test_repo{n}.py" for n in range(8)]

    process, _ = harness([_entry("app/repo.py", contracts, [1], mutants=5000)])

    assert process.returncode == 0, process.stderr
    assert "::warning::mutation plan: app/repo.py (services) is estimated at" in process.stdout


def test_each_module_carries_its_mutant_estimate_to_the_shard(harness: PlanRun) -> None:
    _, outputs = harness([_entry("app/a.py", [UNIT_TEST], [1], mutants=42)])

    assert _groups(outputs)[0][0]["mutants"] == "42"


class TestAModuleMeasuredOnAnEarlierRunIsPlannedAtThatCost:
    """No static feature predicts the slow modules (#1799: liveness.py estimated 36 s, took 673 s)."""

    SLOW: ClassVar[dict[str, float]] = {f"app/m{i}.py": 500.0 for i in range(10)}

    def _entries(self) -> list[dict[str, object]]:
        return [_entry(module, [UNIT_TEST], [1]) for module in self.SLOW]

    def test_unmeasured_modules_are_planned_from_the_estimate(self, harness: PlanRun) -> None:
        _, outputs = harness(self._entries())

        assert int(outputs["count"]) == 1

    def test_measured_modules_get_the_shards_their_real_cost_needs(self, harness: PlanRun) -> None:
        process, outputs = harness(self._entries(), {"101": self.SLOW})

        assert process.returncode == 0, process.stderr
        assert int(outputs["count"]) == len(self.SLOW)
        assert all(len(group) == 1 for group in _groups(outputs))
        assert all(group[0]["seconds"] == "500.0" for group in _groups(outputs))

    def test_one_module_alone_over_the_budget_adds_no_shards(self, harness: PlanRun) -> None:
        # More shards cannot split a single module, so a 673 s module takes one
        # shard of its own and the 39 cheap ones take only what their cost needs.
        entries = [_entry(f"app/m{i}.py", [UNIT_TEST], [1]) for i in range(40)]

        process, outputs = harness(entries, {"101": {"app/m0.py": 673.0}})

        assert process.returncode == 0, process.stderr
        cheap = math.ceil(39 * (OVERHEAD + UNIT_RATE) / SHARD_BUDGET_SECONDS)
        assert int(outputs["count"]) == 1 + cheap
        assert _shard_of(outputs, "app/m0.py") == ["app/m0.py"]

    def test_the_newest_runs_measurement_wins(self, harness: PlanRun) -> None:
        _, outputs = harness(
            [_entry("app/a.py", [UNIT_TEST], [1])],
            {"101": {"app/a.py": 900.0}, "205": {"app/a.py": 40.0}},
        )

        ((module,),) = _groups(outputs)
        assert module["seconds"] == "40.0"


class TestAModuleOverTheBudgetIsSplitIntoParts:
    """#2232: todos.py (1218 mutants) ran in one shard under one cap and could never finish.

    A part mutates a slice of the changed lines and packs like a module; the module is
    proven only when every part passes, each judged against all the module's lines.
    """

    MODULE = "app/big.py"
    RANGES: ClassVar[list[list[int]]] = [[10, 12], [20, 40]]
    # Four lines a budget's worth of mutants each, and lines 11 and 30 with none estimated.
    PER_LINE = int((SHARD_BUDGET_SECONDS - OVERHEAD) / UNIT_RATE)
    LINES: ClassVar[list[list[int]]] = [
        [10, PER_LINE],
        [12, PER_LINE],
        [20, PER_LINE],
        [40, PER_LINE],
    ]

    def _entry(self) -> dict[str, object]:
        return {
            "module": self.MODULE,
            "testfiles": [UNIT_TEST],
            "changed_lines": self.RANGES,
            "mutants": 4 * self.PER_LINE,
            "mutant_lines": self.LINES,
        }

    def _parts(self, outputs: dict[str, str]) -> list[dict[str, str]]:
        return sorted(
            (entry for group in _groups(outputs) for entry in group),
            key=lambda entry: entry["part"],
        )

    def test_each_part_mutates_a_disjoint_slice_and_together_every_changed_line(
        self, harness: PlanRun
    ) -> None:
        process, outputs = harness([self._entry()])

        assert process.returncode == 0, process.stderr
        parts = self._parts(outputs)
        assert [p["part"] for p in parts] == ["1/4", "2/4", "3/4", "4/4"]
        scopes = [json.loads(p["scope"]) for p in parts]
        assert scopes == [[[10, 10]], [[11, 12]], [[20, 20]], [[21, 40]]]
        lines = [line for scope in scopes for start, end in scope for line in range(start, end + 1)]
        changed = [line for start, end in self.RANGES for line in range(start, end + 1)]
        assert sorted(lines) == changed
        # Survivors are judged against the module's lines, never a part's slice.
        assert {p["ranges"] for p in parts} == {json.dumps(self.RANGES, separators=(",", ":"))}

    def test_the_parts_run_on_shards_of_their_own_each_within_the_budget(
        self, harness: PlanRun
    ) -> None:
        process, outputs = harness([self._entry()])

        assert int(outputs["count"]) == 4
        assert [item["label"] for item in _matrix(outputs)] == [
            f"{self.MODULE} (part {n}/4)" for n in range(1, 5)
        ]
        assert all(int(p["mutants"]) == self.PER_LINE for p in self._parts(outputs))
        assert "::warning::" not in process.stdout
        assert f"{self.MODULE} is estimated over the" in process.stdout

    def test_a_module_whose_mutants_start_on_one_line_stays_whole(self, harness: PlanRun) -> None:
        entry = self._entry() | {"mutant_lines": [[10, 4 * self.PER_LINE]]}

        _, outputs = harness([entry])

        ((only,),) = _groups(outputs)
        assert "part" not in only

    def test_a_first_cut_that_leaves_a_part_over_the_budget_is_cut_finer(
        self, harness: PlanRun
    ) -> None:
        # Two parts by cost, but lines 12 and 20 together are over a budget's worth.
        sizes = [int(0.75 * self.PER_LINE), int(0.75 * self.PER_LINE), int(0.45 * self.PER_LINE)]
        lines = [[line, n] for line, n in zip((10, 12, 20), sizes, strict=True)]
        entry = self._entry() | {"mutants": sum(sizes), "mutant_lines": lines}

        _, outputs = harness([entry])

        assert [int(p["mutants"]) for p in self._parts(outputs)] == sizes

    def test_parts_are_the_fewest_that_fit_not_cut_at_the_average_weight(
        self, harness: PlanRun
    ) -> None:
        # 2600 mutants over a 1333-mutant budget average to 3 parts, but 700+620 and 700+580 fit.
        sizes = [700, 620, 700, 580]
        lines = [[line, n] for line, n in zip((10, 12, 20, 40), sizes, strict=True)]
        entry = self._entry() | {"mutants": sum(sizes), "mutant_lines": lines}

        _, outputs = harness([entry])

        assert [int(p["mutants"]) for p in self._parts(outputs)] == [1320, 1280]

    def test_a_measured_module_is_cut_where_the_budget_runs_out(self, harness: PlanRun) -> None:
        # 525 s measured over 5 mutants: lines 10 and 12 (3 mutants) fit 420 s, line 20 does not join.
        entry = self._entry() | {
            "mutants": 5,
            "mutant_lines": [[10, 1], [12, 2], [20, 2]],
            "changed_lines": [[10, 20]],
        }

        _, outputs = harness([entry], {"101": {self.MODULE: 525.0}})

        parts = self._parts(outputs)
        assert [json.loads(p["scope"]) for p in parts] == [[[10, 12]], [[13, 20]]]

    def test_a_module_split_on_an_earlier_run_is_planned_at_its_parts_total(
        self, harness: PlanRun
    ) -> None:
        # Three parts measured 30 s each: the module costs 90 s less the setup two extra parts paid.
        earlier = {f"{self.MODULE} (part {n}/3)": 30.0 for n in (1, 2, 3)}

        _, outputs = harness([self._entry()], {"101": earlier})

        ((module,),) = _groups(outputs)
        assert float(module["seconds"]) == 90.0 - 2 * OVERHEAD

    def test_a_run_that_measured_only_some_parts_measured_nothing(self, harness: PlanRun) -> None:
        earlier = {f"{self.MODULE} (part {n}/3)": 30.0 for n in (1, 3)}

        _, outputs = harness([self._entry()], {"101": earlier})

        assert all("seconds" not in p for p in self._parts(outputs))
        assert int(outputs["count"]) == 4

    def _fine_entry(self) -> dict[str, object]:
        # Eight lines of half a budget each: the estimate cuts them two lines to a part.
        lines = [[10 + n, self.PER_LINE // 2] for n in range(8)]
        return self._entry() | {
            "changed_lines": [[10, 17]],
            "mutants": 4 * self.PER_LINE,
            "mutant_lines": lines,
        }

    def test_a_part_stopped_at_its_cap_is_cut_finer_on_the_next_plan(
        self, harness: PlanRun
    ) -> None:
        """#2232: a capped part burned its shard's budget, and every later plan packed it the same."""
        capped = {f"{self.MODULE} (part 1/4)": {"seconds": 1075, "mutants": self.PER_LINE}}

        _, before = harness([self._fine_entry()])
        process, after = harness([self._fine_entry()], bounds={"101": capped})

        assert process.returncode == 0, process.stderr
        assert len(self._parts(before)) == 4
        # 1075 s over a budget's worth of mutants: no two lines fit one budget any more,
        # and a line is never cut, so each takes a part and a shard of its own.
        parts = self._parts(after)
        assert [int(p["mutants"]) for p in parts] == [self.PER_LINE // 2] * 8
        assert int(after["count"]) == 8
        assert all(float(p["at_least"]) > SHARD_BUDGET_SECONDS / 2 for p in parts)

    def test_a_newer_runs_measurement_replaces_an_older_bound(self, harness: PlanRun) -> None:
        capped = {f"{self.MODULE} (part 1/4)": {"seconds": 1075, "mutants": self.PER_LINE}}

        _, outputs = harness(
            [self._fine_entry()], {"205": {self.MODULE: 100.0}}, bounds={"101": capped}
        )

        ((module,),) = _groups(outputs)
        assert module["seconds"] == "100.0"
        assert "at_least" not in module


GH_STUB = """#!/usr/bin/env python3
import json, os, pathlib, sys
calls = pathlib.Path(os.environ["GH_CALLS"])
calls.write_text(calls.read_text() + " ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] == "api":
    print(json.dumps([9, 7, 5]))
elif sys.argv[1:3] == ["run", "download"] and sys.argv[3] == "9":
    out = pathlib.Path(sys.argv[sys.argv.index("-D") + 1]) / "mutation-durations-0"
    out.mkdir(parents=True)
    (out / "shard.durations.json").write_text(json.dumps({"app/a.py": 42.0}))
"""


def test_history_lands_the_durations_of_this_prs_earlier_runs(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(GH_STUB)
    (bin_dir / "gh").chmod(0o755)
    calls = tmp_path / "calls"
    calls.write_text("")
    history = tmp_path / "history"

    process = subprocess.run(
        [sys.executable, str(PLAN_SCRIPT), "history"],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "GH_CALLS": str(calls),
            "GITHUB_REPOSITORY": "acme/gaia",
            "PR_BRANCH": "feat/x",
            "PR_NUMBER": "2241",
            "MUTATION_HISTORY_DIR": str(history),
        },
    )

    assert process.returncode == 0, process.stderr
    downloads = [line for line in calls.read_text().splitlines() if line.startswith("run download")]
    # Each run is asked for its durations only, never its multi-MB shard logs.
    assert [line.split()[2] for line in downloads] == ["9", "7", "5"]
    assert all("-p mutation-durations-*" in line for line in downloads)
    assert "branch=feat/x&event=pull_request" in calls.read_text()
    # Runs are kept only when they belong to this PR, not to another that reused the branch name.
    assert "index(2241)" in calls.read_text()
    assert "1 module(s) measured across 3 run(s)" in process.stdout


# ---------------------------------------------------------------------------
# Reuse — a module this PR already proved clean, at the same content, is not
# mutated again. #2232 changed 513 modules: about 10 hours of mutation that
# every push repeated in full, past what 24 shards can finish, so 121 modules
# never reached a verdict at all.
# ---------------------------------------------------------------------------

REUSED_MODULE = "app/a.py"
REUSED_TEST = "tests/unit/test_a.py"


def _sandbox_key(tmp_path: Path, entry: dict[str, object]) -> str:
    """Compute `entry`'s proof key with the sandboxed planner's own code."""
    spec = importlib.util.spec_from_file_location(
        "sandbox_mutation", tmp_path / "scripts" / "ci" / "mutation.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered first: its dataclasses resolve their own module while they are built.
    sys.modules[spec.name] = module
    sys.path.insert(0, str(tmp_path / "scripts" / "ci"))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(tmp_path / "scripts" / "ci"))
        del sys.modules[spec.name]
    return str(module.ModuleWork.from_matrix(entry).proof_key())


def _write(tmp_path: Path, relative: str, text: str) -> None:
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class TestReuse:
    @pytest.fixture
    def proven(self, tmp_path: Path, harness: PlanRun) -> dict[str, object]:
        _write(tmp_path, f"apps/api/{REUSED_MODULE}", "def f():\n    return 1\n")
        _write(tmp_path, f"apps/api/{REUSED_TEST}", "def test_f():\n    assert f() == 1\n")
        _write(tmp_path, "apps/api/tests/conftest.py", "")
        return _entry(REUSED_MODULE, [REUSED_TEST], [2])

    def test_a_module_proven_at_the_same_content_is_not_mutated_again(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        key = _sandbox_key(tmp_path, proven)

        process, outputs = harness([proven], proofs={"101": {REUSED_MODULE: key}})

        assert process.returncode == 0, process.stderr
        assert outputs["count"] == "0"
        assert REUSED_MODULE in process.stdout

    def test_a_reused_proof_is_carried_into_this_runs_artifact(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        key = _sandbox_key(tmp_path, proven)

        harness([proven], proofs={"101": {REUSED_MODULE: key}})

        carried = json.loads((tmp_path / "carried.proofs.json").read_text())
        assert carried == {REUSED_MODULE: key}

    def test_only_the_unproven_modules_are_planned(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        key = _sandbox_key(tmp_path, proven)
        fresh = _entry("app/b.py", [UNIT_TEST], [1])

        _, outputs = harness([proven, fresh], proofs={"101": {REUSED_MODULE: key}})

        assert [[m["module"] for m in group] for group in _groups(outputs)] == [["app/b.py"]]

    @pytest.mark.parametrize(
        "changed",
        [
            f"apps/api/{REUSED_MODULE}",
            f"apps/api/{REUSED_TEST}",
            "apps/api/tests/conftest.py",
            "apps/api/tests/helpers.py",
            "uv.lock",
            "scripts/ci/lib/mutation_report.py",
            "scripts/test/mutmut_decorated_patch.py",
            "scripts/test/mutmut_diff_scope.py",
            "scripts/test/mutmut_new_helper.py",
            "apps/api/tests/hypothesis_profiles.py",
        ],
    )
    def test_a_change_to_anything_the_proof_rests_on_mutates_it_again(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object], changed: str
    ) -> None:
        key = _sandbox_key(tmp_path, proven)
        target = tmp_path / changed
        _write(tmp_path, changed, (target.read_text() if target.exists() else "") + "\n# edit\n")

        _, outputs = harness([proven], proofs={"101": {REUSED_MODULE: key}})

        assert outputs["count"] == "1"

    def test_new_changed_lines_in_a_proven_module_mutate_it_again(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        key = _sandbox_key(tmp_path, proven)

        _, outputs = harness(
            [_entry(REUSED_MODULE, [REUSED_TEST], [1, 2])], proofs={"101": {REUSED_MODULE: key}}
        )

        assert outputs["count"] == "1"

    def test_a_proof_for_another_module_proves_nothing(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        key = _sandbox_key(tmp_path, proven)

        _, outputs = harness([proven], proofs={"101": {"app/other.py": key}})

        assert outputs["count"] == "1"
