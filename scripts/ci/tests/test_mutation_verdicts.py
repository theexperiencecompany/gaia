"""The mutation lane's verdict per mutmut outcome, end to end through `mutation.py shard`.

Every way a module's mutmut run can end is pinned here as the verdict the gate
reads (`mutation/<module>`'s status) and the shard's exit code. That is the
lane's contract with the quality gate, so it is what any rewrite of the lane
must reproduce: the same table, driven against the real script.

The sandbox's venv python is a fake that plays one scripted mutmut run per
module (its output, exit code and mutants/ tree, then what `mutmut results`,
`mutmut show`, the survivor classifier, the gap detector and a plain pytest
re-run answer) and hands every other call to the real interpreter, so the
shard, the report, `verdict.py emit` and the record merge all run as
themselves. Real mutmut against apps/api is far too heavy for a test run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from doc_shape import mapping
import pytest
from sandbox import VERDICT_FILES

CI = Path(__file__).resolve().parent.parent
MUTATION = CI / "mutation.py"
MODULE = "app/services/x.py"
SLUG = "app_services_x"
KILLED = "app.services.x.x_total__mutmut_1"
OTHER = "app.services.x.x_total__mutmut_2"

FAKE_VENV_PYTHON = f"""#!{sys.executable}
import json
import os
from pathlib import Path
import shutil
import sys
import time

SCENARIOS = Path(os.environ["MUTATION_SCENARIOS"])
REAL = {sys.executable!r}
args = sys.argv[1:]


def slug(module):
    return module.removesuffix(".py").replace("/", "_")


def scenarios(start):
    # The plan of each module the mutmut run above this directory mutated.
    for directory in (start, *start.parents):
        marker = directory / ".scenario-modules"
        if marker.exists():
            return [SCENARIOS / line for line in marker.read_text().splitlines()]
    raise SystemExit(f"fake venv python: no scenario marker above {{start}}")


def answer(directory, name, default=""):
    path = directory / name
    return path.read_text() if path.exists() else default


if args[:1] == ["-c"]:
    slugs = [slug(module) for module in json.loads(os.environ["MUTMUT_SCOPES"])]
    Path(".scenario-modules").write_text("\\n".join(slugs))
    # A plan that stops the run answers first: mutmut's passes come before any mutant.
    plans = sorted((SCENARIOS / name for name in slugs), key=lambda p: not (p / "stops").exists())
    # What mutmut was asked to do, for the test to read back.
    seen = {{
        name: os.environ.get(name)
        for name in (
            "MUTMUT_SCOPES",
            "MUTMUT_MAX_CHILDREN",
            "MUTMUT_WORKER_SLOT_DIR",
            "OPENBLAS_NUM_THREADS",
            "OMP_NUM_THREADS",
        )
    }}
    seen["slot_dir_exists"] = Path(seen["MUTMUT_WORKER_SLOT_DIR"] or "/nonexistent").is_dir()
    for plan in plans:
        (plan / "seen.json").write_text(json.dumps(seen))
        sys.stdout.write(answer(plan, "mutmut.out"))
        if (plan / "stops").exists():
            sys.exit(1)
        if (plan / "mutants").is_dir():
            shutil.copytree(plan / "mutants", "mutants", dirs_exist_ok=True)
        # The markers come from the plugin mutation.py loads; no directory, no plugin.
        if (plan / "in-test").is_dir() and "MUTMUT_IN_TEST_DIR" in os.environ:
            shutil.copytree(plan / "in-test", os.environ["MUTMUT_IN_TEST_DIR"], dirs_exist_ok=True)
        time.sleep(float(answer(plan, "sleep", "0")))
    sys.exit(max(int(answer(plan, "mutmut.rc", "0")) for plan in plans))
if args[:3] == ["-m", "mutmut", "results"]:
    plans = scenarios(Path.cwd())
    sys.stdout.write("".join(answer(plan, "results") for plan in plans))
    sys.exit(max(int(answer(plan, "results.rc", "0")) for plan in plans))
if args[:3] == ["-m", "mutmut", "show"]:
    print(f"# {{args[3]}}: survived")
    print("--- app/services/x.py")
    print("+++ app/services/x.py")
    print("@@ -1,2 +1,2 @@")
    print(" def total(a, b):")
    print("-    return a + b")
    print("+    return a - b")
    sys.exit(0)
if args[:2] == ["-m", "pytest"]:
    sys.exit(int(answer(scenarios(Path.cwd())[0], "plain.rc", "0")))
if args and args[0].endswith("mutation_classify.py"):
    plan = SCENARIOS / slug(args[4])
    (plan / "classified-against").write_text(args[3])
    name = args[1].strip().rsplit(": ", 1)[0]
    verdicts = dict(row.split("\\t") for row in answer(plan, "classify").splitlines())
    verdict = verdicts.get(name, "")
    print(verdict)
    sys.exit(0 if verdict == "EQUIV" else 1)
if args and args[0].endswith("mutation_gap.py"):
    module = args[1].split("apps/api/", 1)[1]
    # The real helper asks mutmut where the code is, and mutmut reads
    # [tool.mutmut] from the cwd: run it anywhere without that section and it
    # dies before it can say whether the changed lines were reachable.
    if not (Path.cwd() / "pyproject.toml").exists():
        print("mutation_gap: cwd has no [tool.mutmut] pyproject.toml", file=sys.stderr)
        sys.exit(1)
    print(answer(SCENARIOS / slug(module), "gap"), end="")
    sys.exit(0)
os.execv(REAL, [REAL, *args])
"""


@dataclass
class Run:
    """One scripted mutmut run and everything asked about it afterwards."""

    output: str = ""
    rc: int = 0
    mutants: dict[str, str] = field(default_factory=dict)
    results: dict[str, str] = field(default_factory=dict)
    results_rc: int = 0
    classify: dict[str, str] = field(default_factory=dict)
    gap: str = ""
    plain_rc: int = 0
    raw_results: str | None = None
    killed_in_test: dict[str, str] = field(default_factory=dict)
    sleep: float = 0


@dataclass
class Outcome:
    returncode: int
    status: str
    verdict: dict[str, object]
    output: str


def _results(statuses: dict[str, str]) -> str:
    return "".join(f"    {name}: {status}\n" for name, status in statuses.items())


def _meta(exit_codes: dict[str, int]) -> str:
    return json.dumps(
        {
            "exit_code_by_key": exit_codes,
            "hash_by_function_name": {},
            "type_check_error_by_key": {},
            "durations_by_key": {},
            "estimated_durations_by_key": {},
        }
    )


def _write_scenario(root: Path, module: str, run: Run) -> None:
    plan = root / module.removesuffix(".py").replace("/", "_")
    plan.mkdir(parents=True)
    (plan / "mutmut.out").write_text(run.output)
    (plan / "mutmut.rc").write_text(str(run.rc))
    for relative, body in run.mutants.items():
        path = plan / "mutants" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    results = run.raw_results if run.raw_results is not None else _results(run.results)
    (plan / "results").write_text(results)
    (plan / "results.rc").write_text(str(run.results_rc))
    (plan / "classify").write_text("".join(f"{k}\t{v}\n" for k, v in run.classify.items()))
    (plan / "gap").write_text(run.gap)
    (plan / "plain.rc").write_text(str(run.plain_rc))
    (plan / "sleep").write_text(str(run.sleep))
    (plan / "in-test").mkdir()
    for mutant, test in run.killed_in_test.items():
        (plan / "in-test" / mutant).write_text(test)


def _sandbox(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    api = root / "apps" / "api"
    (api / "app" / "services").mkdir(parents=True)
    (api / "tests" / "unit").mkdir(parents=True)
    (api / "scripts").mkdir()
    for name in ("x", "y"):
        (api / "app" / "services" / f"{name}.py").write_text("def total(a, b):\n    return a + b\n")
        (api / "tests" / "unit" / f"test_{name}.py").write_text("def test_t():\n    assert True\n")
    (api / "pyproject.toml").write_text('[tool.mutmut]\nsource_paths = ["app"]\n')
    (api / "pytest.ini").write_text("[pytest]\n")
    scripts = root / "scripts" / "ci"
    (scripts / "lib").mkdir(parents=True)
    for name in (
        MUTATION.name,
        *VERDICT_FILES,
        "lib/log.sh",
        "lib/mutation_gap.py",
        "lib/mutation_report.py",
        "lib/local_store.py",
    ):
        shutil.copy(CI / name, scripts / name)
    # The shard sizes its mutant workers from the test suite's Redis DB block.
    (api / "tests").mkdir(exist_ok=True)
    shutil.copy(CI.parents[1] / "apps/api/tests/redis_dbs.py", api / "tests" / "redis_dbs.py")
    venv_python = root / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text(FAKE_VENV_PYTHON)
    venv_python.chmod(0o755)
    return root


def _command(root: Path, verb: str) -> list[str]:
    return [sys.executable, str(root / "scripts" / "ci" / MUTATION.name), verb]


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    env = dict(os.environ)
    env.pop("GAIA_TEST_SERVICES_LANE", None)
    env.update(
        MUTATION_SCENARIOS=str(tmp_path / "scenarios"),
        MUTMUT_WORKDIR_BASE=str(work),
        RUNNER_TEMP=str(tmp_path / "runner-temp"),
        **extra,
    )
    return env


def _group(*modules: str) -> str:
    return json.dumps(
        [
            {
                "module": module,
                "testfiles": json.dumps([f"tests/unit/test_{Path(module).stem}.py"]),
                "ranges": "[[2,2]]",
                "mutants": "1",
            }
            for module in modules
        ]
    )


def _verdict(tmp_path: Path, module: str) -> dict[str, object]:
    path = Path(os.environ["GAIA_VERDICT_DIR"]) / "mutation" / f"{module}.json"
    return mapping(json.loads(path.read_text()))


def _shard(tmp_path: Path, run: Run) -> Outcome:
    root = _sandbox(tmp_path)
    _write_scenario(tmp_path / "scenarios", MODULE, run)
    result = subprocess.run(
        _command(root, "shard"),
        cwd=root,
        env=_env(tmp_path, GROUP=_group(MODULE), SHARD_LOG=str(root / "shard.log")),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    output = result.stdout + result.stderr
    verdict = _verdict(tmp_path, MODULE)
    return Outcome(result.returncode, str(verdict["status"]), verdict, output)


STATS = {"mutmut-stats.json": "{}"}
SURVIVOR = {KILLED: "killed", OTHER: "survived"}

# (id, the run, the gate's status, the shard's exit code)
OUTCOMES = [
    ("all-killed", Run(results={KILLED: "killed", OTHER: "killed"}), "pass", 0),
    ("survivor-on-a-changed-line", Run(results=SURVIVOR, classify={OTHER: "CHANGED:2"}), "fail", 1),
    ("survivor-off-the-diff", Run(results=SURVIVOR, classify={OTHER: "UNCHANGED:2"}), "pass", 0),
    ("survivor-equivalent", Run(results=SURVIVOR, classify={OTHER: "EQUIV"}), "pass", 0),
    ("survivor-logging-only", Run(results=SURVIVOR, classify={OTHER: "LOGGING:2"}), "pass", 0),
    ("survivor-unclassifiable", Run(results=SURVIVOR, classify={OTHER: "???"}), "error", 1),
    (
        "no-tests-on-a-changed-line",
        Run(
            results={KILLED: "killed", OTHER: "no tests"},
            classify={OTHER: "CHANGED:2"},
        ),
        "pass",
        0,
    ),
    ("no-mutants-generated", Run(output="Generating mutants\n", mutants=STATS), "skip", 0),
    ("child-never-ran", Run(), "error", 1),
    ("no-state", Run(output="something else exploded\n", rc=1, mutants={"x": ""}), "error", 1),
    (
        "no-covering-test-but-nothing-executable",
        Run(output="could not find any test case for any mutant\n", rc=1),
        "skip",
        0,
    ),
    (
        "no-covering-test-for-executable-lines",
        Run(output="could not find any test case for any mutant\n", rc=1, gap="2\n"),
        "fail",
        1,
    ),
    (
        "clean-run-artifact-of-mutmut",
        Run(output="Failed to run clean test\n", rc=1, plain_rc=0),
        "skip",
        0,
    ),
    (
        "clean-run-really-broken",
        Run(output="Failed to run clean test\n", rc=1, plain_rc=1),
        "error",
        1,
    ),
    (
        "tracer-limitation",
        Run(output="BadTestExecutionCommandsException\n", rc=1, mutants=STATS, plain_rc=0),
        "skip",
        0,
    ),
    (
        "bad-test-command",
        Run(output="BadTestExecutionCommandsException\n", rc=1, mutants=STATS, plain_rc=1),
        "error",
        1,
    ),
    (
        "import-time-self-call",
        Run(output="No such file or directory: '<frozen importlib._bootstrap>'\n", rc=1),
        "skip",
        0,
    ),
    (
        "nonzero-exit-after-mutants-ran",
        Run(output="loguru teardown crash\n", rc=1, mutants=STATS, results={KILLED: "killed"}),
        "pass",
        0,
    ),
    ("results-unreadable", Run(results={KILLED: "killed"}, results_rc=1), "error", 1),
    ("run-interrupted", Run(results={KILLED: "killed", OTHER: "not checked"}), "error", 1),
    ("every-mutant-crashed", Run(results={KILLED: "segfault", OTHER: "segfault"}), "error", 1),
    (
        "status-outside-every-bucket",
        Run(results={KILLED: "killed", OTHER: "check was interrupted by user"}),
        "error",
        1,
    ),
    (
        "tests-of-one-mutant-could-not-run",
        Run(results={KILLED: "killed", OTHER: "suspicious"}),
        "error",
        1,
    ),
    (
        "proved-nothing",
        Run(results={KILLED: "suspicious", OTHER: "no tests"}),
        "error",
        1,
    ),
]


@pytest.mark.parametrize(
    ("run", "status", "returncode"),
    [pytest.param(run, status, rc, id=name) for name, run, status, rc in OUTCOMES],
)
def test_the_gate_reads_each_mutmut_outcome_as(
    tmp_path: Path, run: Run, status: str, returncode: int
) -> None:
    outcome = _shard(tmp_path, run)
    assert (outcome.status, outcome.returncode) == (status, returncode), outcome.output


CRASHED_BESIDE_A_KILL = Run(results={KILLED: "killed", OTHER: "segfault"})


@pytest.mark.skipif(sys.platform != "linux", reason="crashes count only where the memory cap runs")
def test_a_mutant_that_crashes_its_test_process_counts_as_detected(tmp_path: Path) -> None:
    """A runaway mutant under the memory cap can die as a segfault: the suite failed, so it is caught."""
    outcome = _shard(tmp_path, CRASHED_BESIDE_A_KILL)

    assert (outcome.status, outcome.returncode) == ("pass", 0), outcome.output
    assert "1 mutant(s) crashed their test process (segfault)" in outcome.output


@pytest.mark.skipif(sys.platform == "linux", reason="off Linux a segfault is the fork crash")
def test_off_linux_a_crashed_mutant_leaves_the_run_incomplete(tmp_path: Path) -> None:
    outcome = _shard(tmp_path, CRASHED_BESIDE_A_KILL)

    assert (outcome.status, outcome.returncode) == ("error", 1), outcome.output


def test_a_no_state_run_says_how_many_tests_timed_out(tmp_path: Path) -> None:
    outcome = _shard(
        tmp_path,
        Run(
            output="FAILED tests/unit/test_x.py::test_t - Failed: Timeout (>120.0s)\n",
            rc=1,
            mutants={"x": ""},
        ),
    )
    assert "1 test(s) hit the 120s per-test timeout" in str(outcome.verdict["summary"])
    # `mise ci:remote` reads this exact line out of the shard log artifact.
    assert "MUTATION RUN FAILED (no state produced)" in outcome.output


def test_a_no_state_run_names_the_test_that_fails_on_unmutated_code(tmp_path: Path) -> None:
    """Regression: PR #1985's red stats run read as "no state and no timeout", naming no test."""
    outcome = _shard(
        tmp_path,
        Run(
            output="tests/unit/test_x.py::test_kinds_are_the_apps_own_terms FAILED [  1%]\n",
            rc=1,
            mutants={"x": ""},
        ),
    )
    summary = str(outcome.verdict["summary"])
    assert "1 test(s) fail on the unmutated code" in summary
    assert "tests/unit/test_x.py::test_kinds_are_the_apps_own_terms" in summary


def test_a_no_state_run_broken_by_the_runner_is_safe_to_rerun(tmp_path: Path) -> None:
    """Regression: PR #2236's runner ran out of threads; the verdict said to fix the test."""
    outcome = _shard(
        tmp_path,
        Run(
            output=(
                "tests/contracts/test_m.py::test_a_card ERROR [ 88%]\n"
                "    _start_new_thread(self._bootstrap, ())\n"
                "RuntimeError: can't start new thread\n"
                "ERROR tests/contracts/test_m.py::test_a_card - RuntimeError: can't start new thread\n"
            ),
            rc=1,
            mutants={"x": ""},
        ),
    )
    summary = str(outcome.verdict["summary"])
    assert "runner fault (RuntimeError: can't start new thread)" in summary
    assert "re-run once, and if it repeats the tests are leaking that resource" in summary
    assert "fix that test" not in summary


def test_an_assertion_failure_beside_a_runner_fault_is_still_named(tmp_path: Path) -> None:
    """A failing test must not be filed under the runner fault its teardown also hit."""
    outcome = _shard(
        tmp_path,
        Run(
            output=(
                "tests/unit/test_x.py::test_kinds FAILED [ 40%]\n"
                "tests/contracts/test_m.py::test_a_card ERROR [ 88%]\n"
                "RuntimeError: can't start new thread\n"
                "FAILED tests/unit/test_x.py::test_kinds - assert [] == ['unknown']\n"
                "ERROR tests/contracts/test_m.py::test_a_card - RuntimeError: can't start new thread\n"
                "ERROR tests/contracts/test_m.py::test_a_card - ExceptionGroup: errors while tearing down\n"
            ),
            rc=1,
            mutants={"x": ""},
        ),
    )
    summary = str(outcome.verdict["summary"])
    assert (
        "1 test(s) fail on the unmutated code (first: tests/unit/test_x.py::test_kinds)" in summary
    )
    assert "beside a runner fault" in summary
    assert "re-run once" not in summary


def test_an_assertion_that_mentions_a_resource_error_is_not_a_runner_fault(
    tmp_path: Path,
) -> None:
    outcome = _shard(
        tmp_path,
        Run(
            output=(
                "RuntimeError: can't start new thread\n"
                "FAILED tests/unit/test_x.py::test_oom - AssertionError: expected MemoryError\n"
                "ERROR tests/contracts/test_m.py::test_a_card - RuntimeError: can't start new thread\n"
            ),
            rc=1,
            mutants={"x": ""},
        ),
    )
    summary = str(outcome.verdict["summary"])
    assert "(first: tests/unit/test_x.py::test_oom) beside a runner fault" in summary


@pytest.mark.parametrize(
    ("ranges", "testfiles"),
    [
        pytest.param("[]", '["tests/unit/test_x.py"]', id="empty-line-scope"),
        pytest.param("[[2,2]]", '["tests/unit/test_missing.py"]', id="missing-test-file"),
    ],
)
def test_a_module_that_refuses_to_run_is_an_error(
    tmp_path: Path, ranges: str, testfiles: str
) -> None:
    root = _sandbox(tmp_path)
    group = json.dumps(
        [{"module": MODULE, "testfiles": testfiles, "ranges": ranges, "mutants": "1"}]
    )
    result = subprocess.run(
        _command(root, "shard"),
        cwd=root,
        env=_env(tmp_path, GROUP=group, SHARD_LOG=str(root / "shard.log")),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert _verdict(tmp_path, MODULE)["status"] == "error"


def test_a_shard_reports_every_module_and_fails_on_any(tmp_path: Path) -> None:
    root = _sandbox(tmp_path)
    second = "app/services/y.py"
    _write_scenario(tmp_path / "scenarios", MODULE, Run(results={KILLED: "killed"}))
    _write_scenario(
        tmp_path / "scenarios",
        second,
        Run(
            results={"app.services.y.x_total__mutmut_1": "survived"},
            classify={"app.services.y.x_total__mutmut_1": "CHANGED:2"},
        ),
    )
    result = subprocess.run(
        _command(root, "shard"),
        cwd=root,
        env=_env(tmp_path, GROUP=_group(MODULE, second), SHARD_LOG=str(root / "shard.log")),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert _verdict(tmp_path, MODULE)["status"] == "pass"
    assert _verdict(tmp_path, second)["status"] == "fail"
    assert f"mutation failed for: {second}" in result.stdout
    replay = json.loads((root / "shard.verdict.json").read_text())
    assert [m["module"] for m in replay["modules"]] == [MODULE, second]
    # The next plan packs from these: every module the shard ran, timed.
    durations = json.loads((root / "shard.durations.json").read_text())
    assert sorted(durations) == [MODULE, second]
    assert all(isinstance(seconds, float) and seconds > 0 for seconds in durations.values())
    # And the next plan skips only what this shard proved clean: every changed line of the first.
    proofs = json.loads((root / "shard.proofs.json").read_text())
    assert list(proofs) == [MODULE]
    (proof,) = proofs[MODULE]
    assert re.fullmatch(r"[0-9a-f]{64}", proof["key"])
    assert proof["lines"] == proof["judged"] == json.loads(json.loads(_group(MODULE))[0]["ranges"])


SECOND = "app/services/y.py"
Y_KILLED = "app.services.y.x_total__mutmut_1"
STARTED = "Running mutation testing\n"


def _local_sandbox(tmp_path: Path, tests: str = "tests/unit") -> Path:
    """Return a checkout whose diff changed both modules, each mapped to its own test under `tests`."""
    root = _sandbox(tmp_path)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    matrix = [
        {
            "module": module,
            "testfiles": [f"{tests}/test_{Path(module).stem}.py"],
            "changed_lines": [[2, 2]],
            "mutants": 1,
            "mutant_lines": [[2, 1]],
        }
        for module in (MODULE, SECOND)
    ]
    detector = root / "scripts" / "ci" / "lib" / "mutation_matrix.py"
    detector.write_text(f"import sys\nsys.stdin.read()\nprint({json.dumps(json.dumps(matrix))})\n")
    changes = root / "scripts" / "ci" / "changes.sh"
    changes.write_text(f"#!/bin/sh\necho apps/api/{MODULE}\necho apps/api/{SECOND}\n")
    changes.chmod(0o755)
    return root


def _local(tmp_path: Path, root: Path, *modules: str) -> tuple[int, str]:
    result = subprocess.run(
        [*_command(root, "local"), *modules],
        cwd=root,
        env=_env(tmp_path, MUTATION_JOBS="2", MUTMUT_MAX_CHILDREN="1"),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    return result.returncode, result.stdout + result.stderr


def _y_run(status: str, output: str = STARTED) -> Run:
    return Run(output=output, results={Y_KILLED: status}, classify={Y_KILLED: "CHANGED:2"})


def test_local_judges_the_modules_of_one_mutmut_run_each_on_its_own(tmp_path: Path) -> None:
    root = _local_sandbox(tmp_path)
    _write_scenario(tmp_path / "scenarios", MODULE, Run(output=STARTED, results={KILLED: "killed"}))
    _write_scenario(tmp_path / "scenarios", SECOND, _y_run("survived"))

    returncode, output = _local(tmp_path, root, MODULE, SECOND)

    assert returncode == 1, output
    assert "2 of 2 module(s) judged" in output
    assert json.loads(str(_seen(tmp_path)["MUTMUT_SCOPES"])).keys() == {MODULE, SECOND}
    assert f"  pass      {MODULE}" in output
    assert f"  SURVIVORS {SECOND}" in output
    assert "module(s) with survivors on changed lines" in output
    # The survivors view, not just a name: what `mise mutation:one` promises.
    assert "SURVIVORS — 1 surviving mutant(s)" in output
    assert "replay: mise mutation:replay" in output


def test_a_module_the_batch_cannot_judge_gets_a_run_of_its_own(tmp_path: Path) -> None:
    """A timeout in the shared run says nothing about the module: its own run decides."""
    root = _local_sandbox(tmp_path)
    _write_scenario(tmp_path / "scenarios", MODULE, Run(output=STARTED, results={KILLED: "killed"}))
    _write_scenario(tmp_path / "scenarios", SECOND, _y_run("timeout"))

    returncode, output = _local(tmp_path, root, MODULE, SECOND)

    assert returncode == 1, output
    assert "1 of 2 module(s) judged" in output
    assert f"  pass      {MODULE}" in output
    assert f"  ERROR     {SECOND}" in output


def test_a_test_broken_on_unmutated_code_holds_back_only_its_own_module(tmp_path: Path) -> None:
    root = _local_sandbox(tmp_path)
    _write_scenario(tmp_path / "scenarios", MODULE, Run(output=STARTED, results={KILLED: "killed"}))
    # Its output comes first, and mutmut stops there: the shared run never reaches a mutant.
    broken = "tests/unit/test_y.py::test_t FAILED [100%]\n"
    _write_scenario(tmp_path / "scenarios", SECOND, Run(output=broken, rc=1))
    (tmp_path / "scenarios" / SECOND.removesuffix(".py").replace("/", "_") / "stops").write_text("")

    returncode, output = _local(tmp_path, root, MODULE, SECOND)

    assert returncode == 1, output
    assert "1 of 2 module(s) judged" in output
    assert f"  pass      {MODULE}" in output
    assert "1 test(s) fail on the unmutated code" in output


def test_local_mutates_a_clean_module_again_only_once_it_or_its_test_changed(
    tmp_path: Path,
) -> None:
    root = _local_sandbox(tmp_path)
    _clean_scenarios(tmp_path)
    assert _local(tmp_path, root)[0] == 0

    returncode, output = _local(tmp_path, root)
    assert returncode == 0, output
    assert "nothing left to mutate" in output

    with (root / "apps/api/tests/unit/test_y.py").open("a") as test:
        test.write("# weaker now\n")
    returncode, output = _local(tmp_path, root)
    assert returncode == 0, output
    assert f"  pass      {SECOND}" in output
    assert f"  pass      {MODULE}" not in output

    # A module named by hand always runs.
    assert f"  pass      {MODULE}" in _local(tmp_path, root, MODULE)[1]


def _clean_scenarios(tmp_path: Path) -> None:
    for module, name in ((MODULE, KILLED), (SECOND, Y_KILLED)):
        _write_scenario(
            tmp_path / "scenarios", module, Run(output=STARTED, results={name: "killed"})
        )


def test_a_skip_is_not_remembered_as_a_pass(tmp_path: Path) -> None:
    """The tests pass outside mutmut and fail in its clean run: nothing was proved of the lines."""
    root = _local_sandbox(tmp_path)
    for module in (MODULE, SECOND):
        _write_scenario(
            tmp_path / "scenarios", module, Run(output="Failed to run clean test\n", rc=1)
        )

    assert _local(tmp_path, root)[0] == 0
    returncode, output = _local(tmp_path, root)

    assert returncode == 0, output
    assert f"  pass      {MODULE}" in output


def test_a_module_that_fails_when_named_loses_what_was_remembered_of_it(tmp_path: Path) -> None:
    root = _local_sandbox(tmp_path)
    _clean_scenarios(tmp_path)
    assert _local(tmp_path, root)[0] == 0
    plan = tmp_path / "scenarios" / SECOND.removesuffix(".py").replace("/", "_")
    (plan / "results").write_text(f"    {Y_KILLED}: survived\n")
    (plan / "classify").write_text(f"{Y_KILLED}\tCHANGED:2\n")

    assert _local(tmp_path, root, SECOND)[0] == 1
    returncode, output = _local(tmp_path, root)

    assert returncode == 1, output
    assert f"  SURVIVORS {SECOND}" in output
    assert f"  pass      {MODULE}" not in output


def test_local_starts_the_services_only_when_a_module_needs_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The unit tests above have no test-services.sh to start; a contract-mapped module asks for it."""
    root = _local_sandbox(tmp_path, tests="tests/contracts")
    services = root / "scripts" / "ci" / "test-services.sh"
    services.write_text(
        "#!/bin/sh\nshift 2\nexport USE_REAL_SERVICES=1 GAIA_TEST_SERVICES_LANE=12\n"
        "export POSTGRES_URL=postgresql://localhost:1/x REDIS_URL=redis://localhost:1/0\n"
        'exec "$@"\n'
    )

    # Endpoints from anywhere else are not a disposable lane, whatever the shell says.
    monkeypatch.setenv("USE_REAL_SERVICES", "1")
    returncode, output = _local(tmp_path, root)

    assert returncode == 1, output
    # Started over with the endpoints, and a refused shard's reason is named beside its module.
    (line,) = [r for r in output.splitlines() if r.startswith(f"  ERROR     {MODULE}")]
    assert (root / line.rsplit("; ", 1)[1].rstrip(")")).is_file(), line
    assert "services are not reachable" in output


# --- behaviour the rewrite changed, each a bug -------------------------------


def test_a_module_whose_every_mutant_hangs_a_test_is_a_timeout(tmp_path: Path) -> None:
    """Every mutant killed inside a test body is a real timeout.

    The marker file names the test the child died in, so the verdict is a timeout, not "proved nothing".
    """
    test = "tests/unit/test_x.py::test_t"
    outcome = _shard(
        tmp_path,
        Run(
            output="    worker exit code -24\n    worker exit code -24\n",
            results={KILLED: "timeout", OTHER: "timeout"},
            mutants={f"{MODULE}.meta": _meta({KILLED: -24, OTHER: -24})},
            killed_in_test={KILLED: test, OTHER: test},
        ),
    )
    assert (outcome.status, outcome.returncode) == ("error", 1), outcome.output
    assert f"killed inside a test body (first: {KILLED} in {test})" in outcome.output


def test_the_in_test_marker_survives_only_a_child_killed_inside_a_test_body(
    tmp_path: Path,
) -> None:
    """The real plugin: a test that returns or fails clears its marker, one killed mid-body keeps it."""
    (tmp_path / "test_m.py").write_text(
        "import os\n\n"
        "def test_passes():\n    assert True\n\n"
        "def test_fails():\n    assert False\n\n"
        "def test_killed():\n    os._exit(9)\n"
    )
    markers = tmp_path / "in-test"
    markers.mkdir()
    env = {
        **os.environ,
        "PYTHONPATH": str(CI.parent / "test"),
        "MUTMUT_IN_TEST_DIR": str(markers),
        "MUTANT_UNDER_TEST": KILLED,
    }
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:randomly", "-p", "no:cacheprovider"]
    command += ["-p", "mutmut_in_test_marker", "test_m.py"]
    run = subprocess.run(
        command, cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )
    assert run.returncode == 9, run.stdout + run.stderr
    assert {p.name: p.read_text() for p in markers.iterdir()} == {KILLED: "test_m.py::test_killed"}


def test_a_line_that_is_not_a_mutant_does_not_make_a_run_incomplete(tmp_path: Path) -> None:
    """Every stdout line of `mutmut results` counted as a mutant, so a banner failed a graded run."""
    outcome = _shard(
        tmp_path,
        Run(raw_results="mutmut: using cached stats\n" + _results({KILLED: "killed"})),
    )
    assert (outcome.status, outcome.returncode) == ("pass", 0), outcome.output


def test_a_group_whose_testfiles_is_not_a_path_list_is_unreadable(tmp_path: Path) -> None:
    """The GROUP is typed at the boundary: a malformed entry stops the shard before any module.

    It used to reach the module as an argument and fail there, one module at a
    time; the plan never emits one, so either way it is a broken plan job.
    """
    root = _sandbox(tmp_path)
    group = json.dumps(
        [{"module": MODULE, "testfiles": '"tests/unit/test_x.py"', "ranges": "[]", "mutants": "1"}]
    )
    result = subprocess.run(
        _command(root, "shard"),
        cwd=root,
        env=_env(tmp_path, GROUP=group, SHARD_LOG=str(root / "shard.log")),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 1
    assert "could not read its GROUP" in result.stdout


# --- a module split into parts, the services pool and the operator cap -------


def _run_shard(tmp_path: Path, root: Path, group: list[dict[str, str]], **env: str) -> str:
    result = subprocess.run(
        _command(root, "shard"),
        cwd=root,
        env=_env(tmp_path, GROUP=json.dumps(group), SHARD_LOG=str(root / "shard.log"), **env),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    return f"rc={result.returncode}\n{result.stdout}{result.stderr}"


def _seen(tmp_path: Path) -> dict[str, object]:
    return mapping(json.loads((tmp_path / "scenarios" / SLUG / "seen.json").read_text()))


def test_a_part_mutates_only_its_lines_and_is_judged_against_the_whole_modules(
    tmp_path: Path,
) -> None:
    root = _sandbox(tmp_path)
    _write_scenario(
        tmp_path / "scenarios",
        MODULE,
        Run(results=SURVIVOR, classify={OTHER: "CHANGED:2"}),
    )
    part = {
        "module": MODULE,
        "testfiles": json.dumps(["tests/unit/test_x.py"]),
        "ranges": "[[1,2]]",
        "scope": "[[2,2]]",
        "part": "2/2",
        "mutants": "1",
    }
    output = _run_shard(tmp_path, root, [part])
    assert output.startswith("rc=1"), output
    assert _seen(tmp_path)["MUTMUT_SCOPES"] == f'{{"{MODULE}":[[2,2]]}}'
    assert (tmp_path / "scenarios" / SLUG / "classified-against").read_text() == "[[1,2]]"
    lanes = Path(os.environ["GAIA_VERDICT_DIR"]) / "mutation" / MODULE
    verdict = mapping(json.loads((lanes / "part-2-of-2.json").read_text()))
    assert verdict["status"] == "fail"
    # The whole module has no lane of its own: only its parts can pass it.
    assert not (lanes.parent / f"{Path(MODULE).name}.json").exists()
    assert json.loads((root / "shard.durations.json").read_text()).keys() == {
        f"{MODULE} (part 2/2)"
    }
    replay = json.loads((root / "shard.verdict.json").read_text())
    assert [m["part"] for m in replay["modules"]] == ["2/2"]


def test_a_contract_mapped_module_gets_every_mutant_worker_on_its_own_slot(
    tmp_path: Path,
) -> None:
    root = _sandbox(tmp_path)
    contracts = root / "apps" / "api" / "tests" / "contracts"
    contracts.mkdir()
    (contracts / "test_x.py").write_text("def test_t():\n    assert True\n")
    _write_scenario(tmp_path / "scenarios", MODULE, Run(results={KILLED: "killed"}))
    result = subprocess.run(
        [*_command(root, "module"), MODULE, "tests/contracts/test_x.py", "[[2,2]]"],
        cwd=root,
        env=_env(tmp_path, MUTMUT_MAX_CHILDREN="6", MUTMUT_KEEP_WORKDIR="1"),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    seen = _seen(tmp_path)
    assert seen["MUTMUT_MAX_CHILDREN"] == "6"
    assert seen["slot_dir_exists"] is True


def test_mutmut_runs_with_single_threaded_native_math_pools(tmp_path: Path) -> None:
    """Regression: PR #2236's stats run hit RLIMIT_DATA on OpenBLAS's reserved, never-used pools."""
    root = _sandbox(tmp_path)
    _write_scenario(tmp_path / "scenarios", MODULE, Run(results={KILLED: "killed"}))
    output = _run_shard(tmp_path, root, json.loads(_group(MODULE)), OPENBLAS_NUM_THREADS="8")
    assert output.startswith("rc=0"), output
    seen = _seen(tmp_path)
    assert (seen["OPENBLAS_NUM_THREADS"], seen["OMP_NUM_THREADS"]) == ("1", "1")


@pytest.mark.parametrize("cap", ["0", "ten", ""])
def test_a_bad_operator_cap_stops_the_shard_before_any_module(tmp_path: Path, cap: str) -> None:
    root = _sandbox(tmp_path)
    _write_scenario(tmp_path / "scenarios", MODULE, Run(results={KILLED: "killed"}))
    output = _run_shard(tmp_path, root, json.loads(_group(MODULE)), MUTMUT_CAP_SECONDS=cap)
    assert output.startswith("rc=2"), output
    assert "MUTMUT_CAP_SECONDS" in output
    assert not (tmp_path / "scenarios" / SLUG / "seen.json").exists()


def test_an_operator_cap_bounds_the_mutmut_run_itself(tmp_path: Path) -> None:
    root = _sandbox(tmp_path)
    _write_scenario(tmp_path / "scenarios", MODULE, Run(results={KILLED: "killed"}, sleep=5))
    result = subprocess.run(
        [*_command(root, "module"), MODULE, "tests/unit/test_x.py", "[[2,2]]"],
        cwd=root,
        env=_env(tmp_path, MUTMUT_CAP_SECONDS="1", MUTATION_VERDICT_DIR=str(tmp_path / "records")),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode != 0, result.stdout + result.stderr
    record = (tmp_path / "records" / f"{MODULE.replace('/', '_')}.verdict.json").read_text()
    assert "past its 1s cap" in record
