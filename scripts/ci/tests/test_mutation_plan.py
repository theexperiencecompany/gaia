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

from collections.abc import Callable, Generator
from contextlib import contextmanager
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import ModuleType
from typing import ClassVar, cast

from github_fake import REPO, Reply, serve
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
PLAN_SCRIPT = REPO_ROOT / "scripts" / "ci" / "mutation.py"
REPORT_LIB = REPO_ROOT / "scripts" / "ci" / "lib" / "mutation_report.py"
CLASSIFIER = REPO_ROOT / "scripts" / "test" / "mutation_classify.py"
GITHUB_LIB = REPO_ROOT / "scripts" / "ci" / "lib" / "github.py"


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
SHARD_DEADLINE_SECONDS = _constant("SHARD_DEADLINE_SECONDS")
SERVICES_PASS_BASE = _constant("SERVICES_PASS_BASE_SECONDS")
SERVICES_PASS_PER_FILE = _constant("SERVICES_PASS_SECONDS_PER_TEST_FILE")
SERVICES_SETUP_PASSES = _constant("SERVICES_SETUP_PASSES")

# Heavy enough that the whole diff needs more than MAX_SHARDS budgets, so the
# bound is what decides the count. Equal costs pack evenly, the first shards
# taking the ceiling of the split.
HUGE_DIFF_MODULES = 430
HUGE_DIFF_MUTANTS = 2000
# Mutants that make a module cost over half the budget, so no two share a shard.
OVER_HALF_A_BUDGET = int((SHARD_BUDGET_SECONDS / 2 - OVERHEAD) / UNIT_RATE) + 1


def _install(scripts: Path) -> None:
    """Copy the script under test plus the lib it sources into the sandbox."""
    shutil.copy(PLAN_SCRIPT, scripts / "mutation.py")
    lib = scripts / "lib"
    lib.mkdir(exist_ok=True)
    shutil.copy(REPORT_LIB, lib / "mutation_report.py")
    shutil.copy(REPORT_LIB.with_name("local_store.py"), lib / "local_store.py")
    shutil.copy(GITHUB_LIB, lib / "github.py")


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
        proofs: dict[str, list[dict[str, object]]] | None = None,
        bounds: dict[str, dict[str, dict[str, float]]] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
        # measured: run id -> {module: seconds}, as `history` lands earlier runs' shards.
        # proofs: run id -> what each of its shards recorded, {module: its proof records}.
        history = tmp_path / "history"
        shutil.rmtree(history, ignore_errors=True)
        for run_id, durations in (measured or {}).items():
            shard = history / run_id / "mutation-durations-0"
            shard.mkdir(parents=True)
            (shard / "shard.durations.json").write_text(json.dumps(durations))
        for run_id, shards in (proofs or {}).items():
            for number, proven in enumerate(shards):
                shard = history / run_id / f"mutation-durations-1{number}"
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
    # every shard ran past its 28-minute deadline. The count follows the cost.
    mutants = int((SHARD_BUDGET_SECONDS / 3 - OVERHEAD) / UNIT_RATE) - 1  # three per shard
    entries = [_entry(f"app/m{i}.py", [UNIT_TEST], [i], mutants=mutants) for i in range(40)]

    process, outputs = harness(entries)

    assert process.returncode == 0, process.stderr
    per_module = OVERHEAD + mutants * UNIT_RATE
    assert int(outputs["count"]) == math.ceil(len(entries) / 3)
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
    # Three repository modules each worth ~12 serial minutes outweigh a shard's worth of
    # cheap unit modules; by count the services pool got one shard for all three.
    contracts = [f"tests/contracts/test_repo{n}.py" for n in range(8)]
    entries = [_entry(f"app/repo{i}.py", contracts, [1], mutants=500) for i in range(3)]
    cheap_one_shard = int(SHARD_BUDGET_SECONDS // (OVERHEAD + UNIT_RATE))
    entries += [_entry(f"app/unit{i}.py", [UNIT_TEST], [i]) for i in range(cheap_one_shard)]

    _, outputs = harness(entries)

    services = [item for item in _matrix(outputs) if item["pool"] == "services"]
    assert len(services) == 3
    # The cheap unit modules fit one budget together.
    assert int(outputs["count"]) == len(services) + 1


def _services_files(count: int) -> list[str]:
    """Return `count` test files, one a contract file, as a repository module's mapped suite has."""
    return [CONTRACT_TEST, *(f"tests/unit/test_mapped{n}.py" for n in range(count - 1))]


# Batch 55 (run 50710729247), services pool: (module, mapped test files, estimated mutants,
# seconds the module really took). Real seconds come from the shards' durations, or, for the
# three modules the deadline cut off mid-run, from two measured passes of their suite plus
# setup: a floor, since their mutants never ran.
BATCH_55_SERVICES: list[tuple[str, int, int, float | None]] = [
    ("app/workers/tasks/workflow_tasks.py", 14, 83, 56.9),
    ("app/db/repositories/todos.py", 24, 9, 688.9),
    ("app/db/repositories/approval_ledger.py", 8, 19, 96.8),
    ("app/models/wait_models.py", 12, 12, 255.0),
    ("app/services/notification/orchestrator.py", 8, 7, 64.6),
    ("app/constants/browser.py", 50, 0, 20 + 2 * 32.9),
    ("app/constants/todos.py", 55, 0, 20 + 2 * 266.1),
    ("app/db/tables/briefings.py", 4, 0, None),
    ("app/models/conversation_log_models.py", 89, 0, None),
    ("app/models/hil_models.py", 44, 0, None),
    ("app/models/trigger_subscription_models.py", 29, 0, None),
    ("app/services/tracked_todo_service.py", 11, 19, 50.0),
    ("app/models/arq_payload.py", 31, 12, 523.8),
    ("app/db/repositories/waits.py", 1, 86, 475.9),
    ("app/db/repositories/conversation_log_reads.py", 14, 14, 295.5),
    ("app/db/repositories/users.py", 38, 5, 20 + 2 * 141.6),
    ("app/models/brief_models.py", 7, 14, None),
    ("app/constants/briefing.py", 77, 0, None),
    ("app/constants/notifications.py", 58, 0, None),
    ("app/db/tables/automation.py", 1, 0, None),
    ("app/db/tables/conversations.py", 3, 0, None),
    ("app/models/conversation_screen_models.py", 12, 0, None),
    ("app/models/todo_models.py", 70, 0, None),
]


def _shard_costs(stdout: str) -> dict[str, int]:
    """Return each shard's estimated seconds by label, as the plan prints them."""
    return {
        label: int(seconds)
        for seconds, label in re.findall(r"~\s*(\d+)s\s+(.+?) \(\d+ of \d+ measured\)", stdout)
    }


class TestAServicesModuleIsCostedByRunningItsWholeSuiteTwiceThenPerMutant:
    """Batch 55: services shards 8/9 and 9/9 took 25 min on a 420 s budget (the estimate was 4-7x low)."""

    # The five whole-module times batch 55 measured: (module, test files, mutants, real seconds).
    MEASURED: ClassVar[list[tuple[str, int, int, float]]] = [
        ("app/db/repositories/todos.py", 24, 9, 688.9),
        ("app/models/arq_payload.py", 31, 12, 523.8),
        ("app/db/repositories/waits.py", 1, 86, 475.9),
        ("app/db/repositories/conversation_log_reads.py", 14, 14, 295.5),
        ("app/models/wait_models.py", 12, 12, 255.0),
    ]

    @pytest.mark.parametrize(("module", "files", "mutants", "real"), MEASURED)
    def test_the_estimate_stays_within_0_6_and_3_times_the_real_seconds(
        self, harness: PlanRun, module: str, files: int, mutants: int, real: float
    ) -> None:
        process, _ = harness([_entry(module, _services_files(files), [1], mutants=mutants)])

        (estimate,) = _shard_costs(process.stdout).values()
        assert 0.6 * real <= estimate <= 3 * real

    def test_no_shard_planned_without_history_outruns_the_deadline_by_real_seconds(
        self, harness: PlanRun
    ) -> None:
        entries = [
            _entry(module, _services_files(files), [1], mutants=mutants)
            for module, files, mutants, _ in BATCH_55_SERVICES
        ]
        real = {module: seconds for module, _, _, seconds in BATCH_55_SERVICES if seconds}

        process, outputs = harness(entries)

        assert process.returncode == 0, process.stderr
        for group in _groups(outputs):
            by_real = sum(real.get(entry["module"], 0.0) for entry in group)
            assert by_real <= SHARD_DEADLINE_SECONDS, [entry["module"] for entry in group]

    def test_a_module_whose_setup_alone_exceeds_the_budget_is_not_split_into_setup_only_parts(
        self, harness: PlanRun
    ) -> None:
        files = 60
        setup = OVERHEAD + SERVICES_SETUP_PASSES * (
            SERVICES_PASS_BASE + files * SERVICES_PASS_PER_FILE
        )
        assert setup > SHARD_BUDGET_SECONDS
        lines = [[line, 5] for line in range(10, 30)]
        entry = {
            "module": "app/wide.py",
            "testfiles": _services_files(files),
            "changed_lines": [[10, 29]],
            "mutants": 100,
            "mutant_lines": lines,
        }

        process, outputs = harness([entry])

        assert process.returncode == 0, process.stderr
        costs = _shard_costs(process.stdout)
        assert len(costs) > 1
        for label, seconds in costs.items():
            # a line is never cut, so a part may fall a line short of the setup it pays
            assert seconds - setup >= setup / 2, (label, seconds)

    def test_a_unit_module_costs_its_overhead_plus_the_per_mutant_rate(
        self, harness: PlanRun
    ) -> None:
        process, _ = harness([_entry("app/plain.py", [UNIT_TEST], [1], mutants=100)])

        assert _shard_costs(process.stdout) == {"app/plain.py": int(OVERHEAD + 100 * UNIT_RATE)}


class TestAModuleMeasuredOnAnEarlierRunIsPlannedAtThatCost:
    """No static feature predicts the slow modules (#1799: liveness.py estimated 36 s, took 673 s)."""

    SLOW: ClassVar[dict[str, float]] = {f"app/m{i}.py": 500.0 for i in range(10)}

    def _entries(self) -> list[dict[str, object]]:
        return [_entry(module, [UNIT_TEST], [1]) for module in self.SLOW]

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
        per_shard = int(SHARD_BUDGET_SECONDS // (OVERHEAD + UNIT_RATE))
        cheap = math.ceil(39 / per_shard)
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
        # Total mutants slightly under 2 budgets: two pairs fit cleanly instead of splitting into 3.
        half = int((SHARD_BUDGET_SECONDS - OVERHEAD) / UNIT_RATE) // 2
        sizes = [half + 10, half - 20, half + 10, half - 30]
        lines = [[line, n] for line, n in zip((10, 12, 20, 40), sizes, strict=True)]
        entry = self._entry() | {"mutants": sum(sizes), "mutant_lines": lines}

        _, outputs = harness([entry])

        assert [int(p["mutants"]) for p in self._parts(outputs)] == [
            sizes[0] + sizes[1],
            sizes[2] + sizes[3],
        ]

    def test_a_measured_module_is_cut_where_the_budget_runs_out(self, harness: PlanRun) -> None:
        # 5 mutants at a rate where 3.5 fit the shard budget: lines 10+12 (3) fit, line 20 splits.
        entry = self._entry() | {
            "mutants": 5,
            "mutant_lines": [[10, 1], [12, 2], [20, 2]],
            "changed_lines": [[10, 20]],
        }
        measured = round(OVERHEAD + 5 * (SHARD_BUDGET_SECONDS - OVERHEAD) / 3.5, 1)

        _, outputs = harness([entry], {"101": {self.MODULE: measured}})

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


# ---------------------------------------------------------------------------
# Reuse — a line of a module already proved clean, at the same content, is not
# mutated again. #2232 changed 513 modules: about 10 hours of mutation that
# every push repeated in full, past what 24 shards can finish, so 121 modules
# never reached a verdict at all. Kept per module only, the same happened to a
# landing with 56 modules over the shard budget (17 of 21 shard hours): no one
# shard proves a split module, so every run started those from zero.
# ---------------------------------------------------------------------------

REUSED_MODULE = "app/a.py"
REUSED_TEST = "tests/unit/test_a.py"
Lines = list[list[int]]


@contextmanager
def _sandboxed(tmp_path: Path) -> Generator[ModuleType]:
    """Load the sandboxed planner itself, for the key it computes and the records a shard writes."""
    scripts = str(tmp_path / "scripts" / "ci")
    spec = importlib.util.spec_from_file_location("sandbox_mutation", f"{scripts}/mutation.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered first: its dataclasses resolve their own module while they are built.
    sys.modules[spec.name] = module
    sys.path.insert(0, scripts)
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.path.remove(scripts)
        del sys.modules[spec.name]


def _proved(
    tmp_path: Path, entry: dict[str, object], lines: Lines, judged: Lines | None = None
) -> dict[str, object]:
    """Return what a shard records of a run that found these lines clean, judged against judged."""
    with _sandboxed(tmp_path) as planner:
        key = planner.ModuleWork.from_matrix(entry).proof_key()
    judged = judged or cast("Lines", entry["changed_lines"])
    return {str(entry["module"]): [{"key": key, "judged": judged, "lines": lines}]}


def _write(tmp_path: Path, relative: str, text: str) -> None:
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _reused_entry(changed: Lines, mutants: dict[int, int]) -> dict[str, object]:
    return {
        "module": REUSED_MODULE,
        "testfiles": [REUSED_TEST],
        "changed_lines": changed,
        "mutants": sum(mutants.values()),
        "mutant_lines": [[line, count] for line, count in mutants.items()],
    }


class TestReuse:
    @pytest.fixture
    def proven(self, tmp_path: Path, harness: PlanRun) -> dict[str, object]:
        _write(tmp_path, f"apps/api/{REUSED_MODULE}", "def f():\n    return 1\n")
        _write(tmp_path, f"apps/api/{REUSED_TEST}", "def test_f():\n    assert f() == 1\n")
        _write(tmp_path, "apps/api/tests/conftest.py", "")
        return _reused_entry([[2, 9]], {2: 1, 5: 1, 9: 1})

    def test_a_module_proven_at_the_same_content_is_not_mutated_again(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        record = _proved(tmp_path, proven, [[2, 9]])

        process, outputs = harness([proven], proofs={"101": [record]})

        assert process.returncode == 0, process.stderr
        assert outputs["count"] == "0"
        assert REUSED_MODULE in process.stdout

    def test_a_reused_proof_is_carried_into_this_runs_artifact(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        useful, stale = _proved(tmp_path, proven, [[2, 4]]), _proved(tmp_path, proven, [[5, 9]])
        cast("list[dict[str, object]]", stale[REUSED_MODULE])[0]["key"] = "0" * 64

        harness([proven], proofs={"101": [useful, stale]})

        assert json.loads((tmp_path / "carried.proofs.json").read_text()) == useful

    def test_a_proof_several_runs_carried_is_carried_on_once(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        """Every plan republished each run's copy, so one proof multiplied by the runs read, every run."""
        one, other = _proved(tmp_path, proven, [[2, 4]]), _proved(tmp_path, proven, [[5, 9]])

        harness([proven], proofs={"101": [one, other], "205": [one], "309": [one, other]})

        carried = json.loads((tmp_path / "carried.proofs.json").read_text())
        records = cast("list[dict[str, object]]", carried[REUSED_MODULE])
        assert sorted(json.dumps(r["lines"]) for r in records) == ["[[2, 4]]", "[[5, 9]]"]

    def test_only_the_unproven_modules_are_planned(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        record = _proved(tmp_path, proven, [[2, 9]])
        fresh = _entry("app/b.py", [UNIT_TEST], [1])

        _, outputs = harness([proven, fresh], proofs={"101": [record]})

        assert [[m["module"] for m in group] for group in _groups(outputs)] == [["app/b.py"]]

    def test_only_the_unproven_lines_are_planned_and_judged_against_every_changed_line(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        record = _proved(tmp_path, proven, [[2, 4], [9, 9]])

        process, outputs = harness([proven], proofs={"101": [record]})

        ((rest,),) = _groups(outputs)
        assert (rest["scope"], rest["part"], rest["ranges"]) == ("[[5,8]]", "1/1", "[[2,9]]")
        with _sandboxed(tmp_path) as planner:
            assert planner.ModuleWork.from_group(rest).is_rest
        assert rest["mutants"] == "1"
        assert f"{REUSED_MODULE}: 4 of 8 changed lines left" in process.stdout

    @pytest.mark.parametrize("runs", [("101", "101"), ("101", "205")], ids=["one run", "two runs"])
    def test_what_two_shards_proved_of_one_module_counts_together(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object], runs: tuple[str, str]
    ) -> None:
        proofs: dict[str, list[dict[str, object]]] = {}
        for run, lines in zip(runs, ([[2, 5]], [[6, 9]]), strict=True):
            proofs.setdefault(run, []).append(_proved(tmp_path, proven, lines))

        _, outputs = harness([proven], proofs=proofs)

        assert outputs["count"] == "0"

    def test_pieces_cut_elsewhere_next_time_keep_the_lines_already_proven(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        """Pieces follow measured speeds, so the next plan cuts the same module at other lines."""
        budget = int((SHARD_BUDGET_SECONDS - OVERHEAD) / UNIT_RATE)
        big = _reused_entry([[10, 17]], dict.fromkeys(range(10, 18), budget // 2))
        _, first = harness([big])
        cut = [json.loads(p["scope"]) for group in _groups(first) for p in group]
        assert sorted(cut) == [[[10, 11]], [[12, 13]], [[14, 15]], [[16, 17]]]

        slower = {f"{REUSED_MODULE} (part 1/4)": {"seconds": 1075, "mutants": budget}}
        record = _proved(tmp_path, big, [[12, 13]])
        _, second = harness([big], proofs={"101": [record]}, bounds={"101": slower})

        again = [json.loads(p["scope"]) for group in _groups(second) for p in group]
        assert sorted(again) == [
            [[10, 10]],
            [[11, 11]],
            [[14, 14]],
            [[15, 15]],
            [[16, 16]],
            [[17, 17]],
        ]

    def test_a_module_measured_whole_costs_only_its_share_for_the_lines_left(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        record = _proved(tmp_path, proven, [[2, 5]])

        _, outputs = harness(
            [proven], {"101": {REUSED_MODULE: OVERHEAD + 90.0}}, proofs={"101": [record]}
        )

        ((rest,),) = _groups(outputs)
        assert float(rest["seconds"]) == OVERHEAD + 30.0

    @pytest.mark.parametrize(
        "changed",
        [
            f"apps/api/{REUSED_MODULE}",
            f"apps/api/{REUSED_TEST}",
            "apps/api/tests/conftest.py",
            "apps/api/tests/unit/index_plans.py",
            "apps/api/tests/helpers.py",
            "uv.lock",
            "scripts/ci/lib/mutation_report.py",
            "scripts/test/mutmut_decorated_patch.py",
            "scripts/test/mutmut_diff_scope.py",
            "scripts/test/mutmut_new_helper.py",
            "apps/api/tests/hypothesis_profiles.py",
            "apps/api/tests/_harness/forks.py",
        ],
    )
    def test_a_change_to_anything_the_proof_rests_on_mutates_every_line_again(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object], changed: str
    ) -> None:
        record = _proved(tmp_path, proven, [[2, 4]])
        target = tmp_path / changed
        _write(tmp_path, changed, (target.read_text() if target.exists() else "") + "\n# edit\n")

        _, outputs = harness([proven], proofs={"101": [record]})

        ((whole,),) = _groups(outputs)
        assert "scope" not in whole

    def test_a_diff_that_grew_mutates_the_proven_lines_again(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        """A mutant is made by the line it starts on and judged by the line that differs.

        Clean on line 2 while line 3 was not this diff's says nothing once line 3 is.
        """
        record = _proved(tmp_path, proven, [[2, 2], [4, 9]], judged=[[2, 2], [4, 9]])

        _, outputs = harness([proven], proofs={"101": [record]})

        ((whole,),) = _groups(outputs)
        assert (whole["ranges"], "scope" in whole) == ("[[2,9]]", False)

    def test_a_survivor_that_was_not_the_diffs_shows_once_the_base_moves(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        """The call starts on line 2, and the argument no test notices is on line 3."""
        call = "    return send(\n        {}=1,\n    )\n"
        mutated = (
            "mutants_x_f__mutmut = {}\n"
            f"def x_f__mutmut_orig():\n{call.format('retries')}"
            f"def x_f__mutmut_1():\n{call.format('XXretriesXX')}"
            "mutants_x_f__mutmut['_mutmut_orig'] = x_f__mutmut_orig\n"
            "mutants_x_f__mutmut['x_f__mutmut_1'] = x_f__mutmut_1\n"
        )
        for root, source in (("apps/api", None), ("work", None), ("work/mutants", mutated)):
            source = source or f"def f():\n{call.format('retries')}"
            _write(tmp_path, f"{root}/{REUSED_MODULE}", source)

        def judged(ranges: str) -> str:
            survivor = "app.a.x_f__mutmut_1: survived"
            return subprocess.run(
                [sys.executable, CLASSIFIER, survivor, tmp_path / "work", ranges, REUSED_MODULE],
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()

        before = _reused_entry([[2, 2]], {2: 1})
        assert judged("[[2,2]]") == "UNCHANGED:3"
        record = _proved(tmp_path, before, [[2, 2]])
        _, outputs = harness([before], proofs={"101": [record]})
        assert outputs["count"] == "0"

        _, outputs = harness([_reused_entry([[2, 3]], {2: 1})], proofs={"101": [record]})

        ((again,),) = _groups(outputs)
        assert "scope" not in again
        assert judged(again["ranges"]) == "CHANGED:3"

    def test_a_diff_that_shrank_keeps_its_proven_lines(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        record = _proved(tmp_path, proven, [[1, 5]], judged=[[1, 20]])

        _, outputs = harness([proven], proofs={"101": [record]})

        ((rest,),) = _groups(outputs)
        assert rest["scope"] == "[[6,9]]"

    def test_a_proof_for_another_module_proves_nothing(
        self, tmp_path: Path, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        (records,) = _proved(tmp_path, proven, [[2, 9]]).values()

        _, outputs = harness([proven], proofs={"101": [{"app/other.py": records}]})

        assert outputs["count"] == "1"

    def test_a_proof_from_before_lines_were_kept_is_left_alone(
        self, harness: PlanRun, proven: dict[str, object]
    ) -> None:
        process, outputs = harness([proven], proofs={"101": [{REUSED_MODULE: "0" * 64}]})

        assert process.returncode == 0, process.stderr
        assert outputs["count"] == "1"


BATCH_BRANCH = "gitea-mq/batch/7"
MANUAL_BRANCH = "feat/x"


def _ci_run(
    run_id: int, branch: str, *, repo: str = REPO, conclusion: str = "success"
) -> dict[str, object]:
    return {
        "id": run_id,
        "head_branch": branch,
        "conclusion": conclusion,
        "head_repository": {"full_name": repo},
    }


def _history(
    tmp_path: Path,
    runs: list[dict[str, object]] | None,
    fake_status: int = 200,
    manual: list[dict[str, object]] | None = None,
    **env_overrides: str,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run `mutation.py history` against the fake GitHub; return it and the run ids `gh run download` was asked for."""
    scripts = tmp_path / "scripts" / "ci"
    scripts.mkdir(parents=True)
    _install(scripts)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    downloads = tmp_path / "downloads.txt"
    gh = bin_dir / "gh"
    gh.write_text(f'#!/usr/bin/env bash\necho "$@" >> {downloads}\n')
    gh.chmod(0o755)
    with serve() as fake:
        fake.on(
            "GET",
            "actions/workflows/ci.yml/runs",
            Reply(status=fake_status, body={"workflow_runs": runs or []}),
            query={"event": "push", "status": "completed"},
        )
        fake.on(
            "GET",
            "actions/workflows/ci.yml/runs",
            Reply(body={"workflow_runs": manual or []}),
            query={"event": "workflow_dispatch", "status": "completed", "branch": MANUAL_BRANCH},
        )
        env = fake.env(
            PATH=f"{bin_dir}:{os.environ['PATH']}",
            MUTATION_HISTORY_DIR=str(tmp_path / "history"),
            **env_overrides,
        )
        done = subprocess.run(
            [sys.executable, str(scripts / "mutation.py"), "history"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    calls = downloads.read_text().splitlines() if downloads.exists() else []
    # Each run is asked for its durations only, never its multi-MB shard logs.
    assert all("-p mutation-durations-*" in call for call in calls)
    return done, [call.split()[2] for call in calls]


def test_history_reads_the_newest_completed_batch_runs_and_nothing_else(tmp_path: Path) -> None:
    """A re-built batch must find the proofs an earlier batch recorded, not a PR run's (there is none)."""
    runs = [
        _ci_run(100, "master"),
        _ci_run(99, BATCH_BRANCH, conclusion="cancelled"),
        _ci_run(98, BATCH_BRANCH, repo="someone/fork"),
        *(
            _ci_run(n, f"gitea-mq/batch/{n}", conclusion="failure" if n % 2 else "success")
            for n in range(97, 89, -1)
        ),
    ]
    done, asked = _history(tmp_path, runs)
    assert done.returncode == 0, done.stderr
    # They download side by side, so in no set order.
    assert sorted(asked, reverse=True) == ["97", "96", "95", "94", "93"]
    assert (tmp_path / "history").is_dir()


@pytest.mark.parametrize(
    ("event", "asked_for"),
    [("workflow_dispatch", ["97", "51"]), ("push", ["97"])],
    ids=["a manual run reads its branch's own", "the queue never trusts a manual run"],
)
def test_history_of_a_manual_run_adds_its_own_branch(
    tmp_path: Path, event: str, asked_for: list[str]
) -> None:
    manual = [
        _ci_run(52, "someone-elses-branch"),
        _ci_run(51, MANUAL_BRANCH, conclusion="failure"),
        _ci_run(50, MANUAL_BRANCH, conclusion="cancelled"),
        _ci_run(49, MANUAL_BRANCH, repo="someone/fork"),
    ]

    done, asked = _history(
        tmp_path,
        [_ci_run(97, BATCH_BRANCH)],
        manual=manual,
        GITHUB_EVENT_NAME=event,
        GITHUB_REF_NAME=MANUAL_BRANCH,
    )

    assert done.returncode == 0, done.stderr
    assert sorted(asked, reverse=True) == asked_for


def test_history_with_no_batch_run_yet_plans_from_the_estimates(tmp_path: Path) -> None:
    done, asked = _history(tmp_path, [_ci_run(1, "master")])
    assert done.returncode == 0, done.stderr
    assert asked == []
    assert "0 earlier run(s)" in done.stdout


def test_history_warns_and_plans_from_the_estimates_when_github_is_unreadable(
    tmp_path: Path,
) -> None:
    done, asked = _history(tmp_path, None, fake_status=404)
    assert done.returncode == 0, done.stderr
    assert asked == []
    assert "::warning::mutation history: the earlier runs are unreadable" in done.stdout


def test_every_shard_a_plan_makes_starts_at_once() -> None:
    # ci.yml's max-parallel is the wave: below MAX_SHARDS, a costly plan's last
    # shards waited behind the first (a p90 of 19 min on the old 20-job pool).
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text())

    max_parallel = workflow["jobs"]["test-mutation"]["strategy"]["max-parallel"]

    # A manual run takes fewer, so it never holds the machines a merge waits for.
    manual, everywhere_else = re.findall(r"\d+", max_parallel)
    assert int(manual) < int(everywhere_else) == MUTATION_WAVE == MAX_SHARDS
