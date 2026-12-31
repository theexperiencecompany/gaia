"""pytest.sh: the Python suite's runner never reads a missing answer as a pass.

Driven as the real script, copied into a throwaway git repo beside the libs it
sources, with the externals it shells out to (uv, stdbuf) replaced by fakes on
PATH. Each test names a defect that let a lane go green on a check it never
ran.
"""

from __future__ import annotations

from collections.abc import Sequence
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import cast

import pytest
from sandbox import VERDICT_FILES

CI = Path(__file__).parent.parent
FORKS = CI.parent.parent / "apps" / "api" / "tests" / "_harness" / "forks.py"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    """Return a git repo holding pytest.sh, its libs and one committed test file."""
    root = tmp_path / "repo"
    scripts = root / "scripts" / "ci"
    (scripts / "lib").mkdir(parents=True)
    for name in (
        "pytest.sh",
        "browser.sh",
        *VERDICT_FILES,
        "lib/log.sh",
        "lib/pinned-release.sh",
    ):
        shutil.copy(CI / name, scripts / name)
    tests = root / "apps" / "api" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_x.py").write_text("def test_x():\n    assert True\n")
    (tests.parent / "pytest.ini").write_text("[pytest]\n")
    _git(root, "init", "-q")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init")
    return root


def _verdicts(tmp_path: Path) -> dict[str, dict[str, object]]:
    root = Path(os.environ["GAIA_VERDICT_DIR"])
    return {
        str(doc["lane"]): doc for doc in (json.loads(p.read_text()) for p in root.rglob("*.json"))
    }


def test_regression_proof_fails_when_the_base_ref_does_not_resolve(tmp_path: Path) -> None:
    """A failed `git diff` is not "no changed tests"; reading it so skipped the lane green."""
    root = _repo(tmp_path)
    result = subprocess.run(
        ["bash", str(root / "scripts" / "ci" / "pytest.sh"), "regression-proof", "origin/nope"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode != 0, result.stdout + result.stderr
    assert "regression-proof" not in _verdicts(tmp_path)


def test_regression_proof_skips_a_diff_with_no_changed_tests(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    result = subprocess.run(
        ["bash", str(root / "scripts" / "ci" / "pytest.sh"), "regression-proof", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _verdicts(tmp_path)["regression-proof"]["status"] == "skip"


# --- slice: nothing an earlier job left behind is ever read -----------------

# `uv run --no-project verdict.py …` runs the real verdict under this test's
# interpreter (it carries defusedxml, as uv's inline-script env does); `uv run
# --frozen pytest …` dies before writing its JUnit, the case a stale report hides.
UV_STUB = f"""\
#!/usr/bin/env bash
if [ "$2" = "--no-project" ]; then shift 2; exec {sys.executable} "$@"; fi
exit 2
"""

STDBUF_STUB = """\
#!/usr/bin/env bash
shift
exec "$@"
"""

STALE_JUNIT = """\
<testsuites><testsuite name="pytest" tests="1" failures="1">
<testcase classname="tests.test_other_pr" name="test_from_another_job"
 file="tests/test_other_pr.py" line="3"><failure message="boom">boom</failure></testcase>
</testsuite></testsuites>
"""


def _run_slice(
    tmp_path: Path, root: Path, uv_stub: str = UV_STUB, **extra_env: str
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in (("uv", uv_stub), ("stdbuf", STDBUF_STUB)):
        stub = bin_dir / name
        stub.write_text(body)
        stub.chmod(0o755)
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "RUNNER_NAME"}
    env.update(
        PATH=f"{bin_dir}:{env['PATH']}",
        RUNNER_TEMP=str(runner_temp),
        SLICE_NAME="unit-a",
        SLICE_PATHS="tests/unit",
        XDIST_N="2",
    )
    env.update(extra_env)
    return subprocess.run(
        ["bash", str(root / "scripts" / "ci" / "pytest.sh"), "slice"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _repo_with_selector(tmp_path: Path) -> Path:
    root = _repo(tmp_path)
    shutil.copy(CI / "test_impact.py", root / "scripts" / "ci" / "test_impact.py")
    return root


def test_slice_ignores_a_selection_an_earlier_job_left_in_the_workspace(tmp_path: Path) -> None:
    """A PR job's selection in the persistent checkout must not narrow a later master run."""
    root = _repo_with_selector(tmp_path)
    stale = root / "apps" / "api" / ".test-impact" / "selected-unit-a.txt"
    stale.parent.mkdir(parents=True)
    stale.write_text("tests/test_other_pr.py::test_from_another_job\n")

    result = _run_slice(tmp_path, root)

    assert "running ALL" in result.stdout, result.stdout + result.stderr
    assert "selected targets" not in result.stdout


def test_slice_reads_the_selection_this_job_wrote(tmp_path: Path) -> None:
    root = _repo_with_selector(tmp_path)
    mine = tmp_path / "runner-temp" / "test-impact" / "selected-unit-a.txt"
    mine.parent.mkdir(parents=True)
    mine.write_text("tests/test_x.py::test_x\n")

    result = _run_slice(tmp_path, root)

    assert "running 1 selected targets" in result.stdout, result.stdout + result.stderr


def test_slice_never_reports_from_an_earlier_jobs_junit(tmp_path: Path) -> None:
    """Pytest died before writing a report; the verdict must not borrow someone else's."""
    root = _repo_with_selector(tmp_path)
    for stale in (
        root / "apps" / "api" / "test-results" / "pytest-unit-a.xml",
        tmp_path / "runner-temp" / "pytest-unit-a.xml",
    ):
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text(STALE_JUNIT)

    result = _run_slice(tmp_path, root)

    assert result.returncode != 0
    verdict = _verdicts(tmp_path)["test-python/unit-a"]
    assert "test_from_another_job" not in json.dumps(verdict), verdict
    assert verdict["status"] == "error"


# Records the suite's argv instead of running it.
RECORDING_UV_STUB = f"""\
#!/usr/bin/env bash
if [ "$2" = "--no-project" ]; then shift 2; exec {sys.executable} "$@"; fi
printf '%s\\n' "$@" > "$REC/suite-argv"
exit 2
"""


def _suite_argv(tmp_path: Path, sha: str, **extra_env: str) -> list[str]:
    rec = tmp_path / f"rec-{sha}"
    rec.mkdir()
    _run_slice(
        tmp_path,
        _repo_with_selector(tmp_path / sha),
        RECORDING_UV_STUB,
        REC=str(rec),
        GITHUB_SHA=sha,
        **extra_env,
    )
    return (rec / "suite-argv").read_text().splitlines()


def _suite_seed(tmp_path: Path, sha: str) -> list[str]:
    return [
        a
        for a in _suite_argv(tmp_path, sha)
        if a.startswith(("--randomly-seed", "--hypothesis-seed"))
    ]


def test_the_gaia_shared_suite_runs_under_the_api_pytest_config(tmp_path: Path) -> None:
    """libs/ has no pytest config, so run from apps/api the suite lost --strict-markers and the timeout."""
    root = _repo(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$PWD" "$@" > "$REC"\n')
    (bin_dir / "uv").chmod(0o755)
    rec = tmp_path / "argv"
    subprocess.run(
        ["bash", str(root / "scripts" / "ci" / "pytest.sh"), "shared-suite"],
        cwd=root,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "REC": str(rec)},
        capture_output=True,
        text=True,
        check=True,
    )
    cwd, *argv = rec.read_text().splitlines()
    config = Path(cwd) / argv[argv.index("-c") + 1]
    assert config.resolve() == (root / "apps" / "api" / "pytest.ini").resolve()


def test_the_test_order_and_examples_are_seeded_by_the_commit(tmp_path: Path) -> None:
    """Unseeded, the order and master's Hypothesis draw changed every run, so a failure came and went."""
    sha = "0a1b2c3d" + "0" * 32
    seed = int(sha[:8], 16)
    assert _suite_seed(tmp_path, sha) == [f"--randomly-seed={seed}", f"--hypothesis-seed={seed}"]
    other = int("f" * 8, 16)
    assert _suite_seed(tmp_path, "f" * 40) == [
        f"--randomly-seed={other}",
        f"--hypothesis-seed={other}",
    ]


# --- flake-gate: pytest-rerunfailures reruns a failure once, in its worker ----

# Fails on its first run in a fresh directory and passes on the rerun: a flake.
FLAKY_TEST = """\
from pathlib import Path


def test_flaky(tmp_path_factory):
    marker = Path(__file__).with_suffix(".ran")
    if not marker.exists():
        marker.write_text("1")
        raise AssertionError("first run")
"""


def _flake_gate_on(
    tmp_path: Path, test_body: str, event: str, **env_extra: str
) -> subprocess.CompletedProcess[str]:
    tests = tmp_path / "suite"
    tests.mkdir()
    (tests / "test_it.py").write_text(test_body)
    env = {**os.environ, **env_extra}
    if event:
        env["GITHUB_EVENT_NAME"] = event
    return subprocess.run(
        [
            "bash",
            str(CI / "pytest.sh"),
            "flake-gate",
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            str(tests),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@pytest.mark.parametrize(
    ("event", "expected"),
    [("pull_request", 1), ("merge_group", 0), ("push", 0)],
)
def test_a_test_that_passes_only_on_its_rerun_fails_the_lane_on_a_pr(
    tmp_path: Path, event: str, expected: int
) -> None:
    """The queue and master must not eject on a flake; a PR push, with a human there, still fails it."""
    result = _flake_gate_on(tmp_path, FLAKY_TEST, event)
    assert result.returncode == expected, result.stdout + result.stderr
    assert "FLAKY" in result.stderr


def test_the_flake_gate_reports_the_test_that_passed_only_on_its_rerun(tmp_path: Path) -> None:
    report = tmp_path / "flaky.json"

    result = _flake_gate_on(tmp_path, FLAKY_TEST, "merge_group", FLAKE_REPORT=str(report))

    assert result.returncode == 0, result.stdout + result.stderr
    (flaky,) = json.loads(report.read_text())
    assert flaky["nodeid"].endswith("test_it.py::test_flaky")
    assert "AssertionError: first run" in flaky["traceback"]


def test_the_flake_gate_reports_no_flaky_test_for_a_clean_run(tmp_path: Path) -> None:
    report = tmp_path / "flaky.json"

    result = _flake_gate_on(
        tmp_path, "def test_ok():\n    pass\n", "merge_group", FLAKE_REPORT=str(report)
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(report.read_text()) == []


def test_a_test_that_fails_twice_is_a_genuine_failure(tmp_path: Path) -> None:
    result = _flake_gate_on(tmp_path, "def test_broken():\n    assert False\n", "merge_group")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FLAKY" not in result.stderr


# --- slice: the merge queue's one retry of what its diff cannot reach ---------

# The real pytest behind `uv run --frozen pytest`, so the forked workers, the flake
# gate's rerun and the retry's fresh process all happen for real. It keeps the three
# plugins the harness environment has and drops the suite's others and their seeds.
REAL_PYTEST_UV_STUB = f"""\
#!/usr/bin/env bash
if [ "$2" = "--no-project" ]; then shift 2; exec {sys.executable} "$@"; fi
[ "$2" = "--frozen" ] && [ "$3" = "pytest" ] || exit 2
shift 3
args=() plugin=0
for a in "$@"; do
  if [ "$plugin" = 1 ]; then
    plugin=0
    case "$a" in xdist|pytest_rerunfailures|tests._harness.forks) args+=(-p "$a") ;; esac
    continue
  fi
  case "$a" in -p) plugin=1 ;; --randomly-seed=*|--hypothesis-seed=*|--timeout=*) ;; *) args+=("$a") ;; esac
done
exec {sys.executable} -m pytest "${{args[@]}}"
"""

# State a worker carries fails it twice in that worker (its first run and
# the flake gate's rerun), as a row another test leaked into a worker's database does.
WORKER_STATE_TEST = """\
import os


def test_worker_state():
    assert "PYTEST_XDIST_WORKER" not in os.environ
"""


def _queue_slice(tmp_path: Path, test_body: str, event: str) -> subprocess.CompletedProcess[str]:
    """Run a slice whose map says the diff (none: HEAD is the map's commit) reaches nothing."""
    root = _repo_with_selector(tmp_path)
    tests = root / "apps" / "api" / "tests"
    (tests / "test_state.py").write_text(test_body)
    (tests / "_harness").mkdir()
    shutil.copy(FORKS, tests / "_harness" / "forks.py")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "state")
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()
    maps = tmp_path / "maps"
    maps.mkdir()
    state = "tests/test_state.py::test_worker_state"
    record = json.dumps(
        {
            "meta": {"sha": head, "slice": "unit-a", "version": 1},
            "files": {"app/x.py": ["tests/test_x.py::test_x"], "app/s.py": [state]},
            "test_files": {
                "tests/test_x.py": ["tests/test_x.py::test_x"],
                "tests/test_state.py": [state],
            },
        }
    )
    # unit-a is pooled, so it reads every map of the pool.
    for letter in "abcd":
        (maps / f"test-impact-map-unit-{letter}.json").write_text(record)
    return _run_slice(
        tmp_path,
        root,
        REAL_PYTEST_UV_STUB,
        SLICE_PATHS="tests",
        MAP_DIR=str(maps),
        GITHUB_EVENT_NAME=event,
        GITHUB_RUN_ID="4711",
    )


def _messages(verdict: dict[str, object]) -> list[object]:
    findings = verdict["findings"]
    assert isinstance(findings, list)
    return [f["message"] for f in cast("list[dict[str, object]]", findings)]


def test_the_queue_keeps_a_group_whose_unreachable_failure_passes_its_retry(
    tmp_path: Path,
) -> None:
    """Run 47614811333: a leaked row failed a test the group never touched, twice in one worker."""
    result = _queue_slice(tmp_path, WORKER_STATE_TEST, "merge_group")

    assert result.returncode == 0, result.stdout + result.stderr
    verdict = _verdicts(tmp_path)["test-python/unit-a"]
    assert verdict["status"] == "pass"
    assert "run 4711" in str(verdict["summary"])
    assert _messages(verdict) == ["RETRIED tests.test_state::test_worker_state"]
    assert "passed on one retry (run 4711): tests/test_state.py::test_worker_state" in result.stderr


def test_a_pr_push_never_retries_its_failure(tmp_path: Path) -> None:
    result = _queue_slice(tmp_path, WORKER_STATE_TEST, "pull_request")

    assert result.returncode != 0, result.stdout + result.stderr
    assert _verdicts(tmp_path)["test-python/unit-a"]["status"] == "fail"


def test_a_failure_its_retry_repeats_still_ejects_the_group(tmp_path: Path) -> None:
    result = _queue_slice(tmp_path, "def test_worker_state():\n    assert False\n", "merge_group")

    assert result.returncode != 0, result.stdout + result.stderr
    verdict = _verdicts(tmp_path)["test-python/unit-a"]
    assert verdict["status"] == "fail"
    assert _messages(verdict) == ["FAILED AGAIN ON RETRY tests.test_state::test_worker_state"]


PINNED_TEST = (
    "import pytest\n\npytestmark = pytest.mark.regression\n\n\ndef test_bug():\n    assert True\n"
)


def _regression_proof_in_scope(tmp_path: Path, test_path: str, *flags: str) -> dict[str, object]:
    """Commit one pinned test at ``test_path``, run regression-proof with ``flags``; return its verdicts."""
    root = _repo(tmp_path)
    pinned = root / "apps" / "api" / test_path
    pinned.parent.mkdir(parents=True, exist_ok=True)
    pinned.write_text(PINNED_TEST)
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "pin")
    subprocess.run(
        ["bash", str(root / "scripts" / "ci" / "pytest.sh"), "regression-proof", *flags, "HEAD~1"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return {lane: doc["status"] for lane, doc in _verdicts(tmp_path).items()}


def test_regression_proof_on_the_pr_tier_proves_a_unit_test_under_its_own_lane(
    tmp_path: Path,
) -> None:
    lanes = _regression_proof_in_scope(
        tmp_path,
        "tests/unit/workers/test_pinned.py",
        "--services",
        "false",
        "--lane",
        "verify-contracts/regression-proof",
    )
    # The fixture has no API venv, so the run stops after the scope; what matters is that it got there.
    assert lanes == {"verify-contracts/regression-proof": "error"}, lanes


def test_regression_proof_on_the_pr_tier_leaves_a_service_tier_test_to_the_queue(
    tmp_path: Path,
) -> None:
    lanes = _regression_proof_in_scope(
        tmp_path, "tests/e2e/test_pinned.py", "--services", "false", "--lane", "lint-python/rp"
    )
    assert lanes == {"lint-python/rp": "skip"}


def test_regression_proof_in_the_queue_leaves_a_unit_test_to_the_pr_tier(tmp_path: Path) -> None:
    lanes = _regression_proof_in_scope(
        tmp_path, "tests/unit/workers/test_pinned.py", "--services", "true"
    )
    assert lanes == {"regression-proof": "skip"}


def _flake_gate_on_exit(tmp_path: Path, code: int, **env: str) -> int:
    fake = tmp_path / "fake-pytest"
    fake.write_text(f"#!/usr/bin/env bash\nexit {code}\n")
    fake.chmod(0o755)
    return subprocess.run(
        ["bash", str(CI / "pytest.sh"), "flake-gate", str(fake)],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    ).returncode


def test_flake_gate_fails_a_full_run_that_collected_nothing(tmp_path: Path) -> None:
    """A whole slice or -m schemathesis collecting nothing is a broken path or marker, not a pass."""
    assert _flake_gate_on_exit(tmp_path, 5) != 0


def test_flake_gate_passes_a_selection_the_markers_deselected(tmp_path: Path) -> None:
    assert _flake_gate_on_exit(tmp_path, 5, FLAKE_GATE_SELECTION="1") == 0


def test_the_slice_takes_its_markers_from_pytest_ini(tmp_path: Path) -> None:
    """It overrode addopts and restated -m, a second copy pytest.ini could drift from."""
    argv = _suite_argv(tmp_path, "c" * 40)
    assert not [a for a in argv if a.startswith("--override-ini") or a == "-m"], argv


@pytest.mark.parametrize(
    ("slice_name", "services", "seconds"),
    [("unit-a", "false", 20), ("contracts-a", "true", 30), ("integration", "true", 90)],
)
def test_the_slice_stops_a_test_that_takes_too_long(
    tmp_path: Path,
    slice_name: str,
    services: str,
    seconds: int,
) -> None:
    """Its own limit: pytest.ini's 300 s only catches a hang, on a busy laptop too."""
    argv = _suite_argv(tmp_path, "c" * 40, SLICE_NAME=slice_name, SLICE_SERVICES=services)

    assert [a for a in argv if a.startswith("--timeout")] == [f"--timeout={seconds}"]


# --- regression-proof: a test tree that cannot be collected on base ----------

# Logs every pytest start, then runs the real interpreter: the count is what the
# normal path's single run is measured by, and nothing about pytest is faked.
COUNTING_PYTHON = f"""\
#!/usr/bin/env bash
if [ "$1" = "-m" ] && [ "$2" = "pytest" ]; then echo run >> "$PYTEST_STARTS"; fi
exec {sys.executable} "$@"
"""

# Fails on base, where app.y has no X, by its assertion: the proof a regression test owes.
PROVEN_ON_BASE = (
    "import pytest\n\nfrom app import y\n\n\n@pytest.mark.regression\n"
    "def test_pins_x():\n    assert hasattr(y, 'X')\n"
)


# The uv workspace the verdict reads its importable roots from: apps/api, and libs where `shared` lives.
WORKSPACE_FILES = {
    "../../pyproject.toml": '[tool.uv.workspace]\nmembers = ["libs", "apps/api"]\n',
    "pyproject.toml": "[project]\nname = 'api'\n",
    "../../libs/pyproject.toml": (
        "[project]\nname = 'gaia-shared'\n"
        '[tool.setuptools.packages.find]\nwhere = ["."]\ninclude = ["shared*"]\n'
    ),
    "../../libs/shared/__init__.py": "",
    "../../libs/shared/py/__init__.py": "",
    "../../libs/shared/py/consts.py": "OTHER = 1\n",
}


def _base_and_head(
    tmp_path: Path,
    head_files: dict[str, str],
    base_files: dict[str, str] | None = None,
    dropped: Sequence[str] = (),
) -> Path:
    """Commit a base whose app.y lacks X (plus ``base_files``), then a head that adds X and ``head_files`` and lacks what is ``dropped``."""
    root = _repo(tmp_path)
    api = root / "apps" / "api"
    (api / "app").mkdir()
    (api / "app" / "__init__.py").write_text("")
    (api / "app" / "y.py").write_text("Y = 1\n")
    (api / "pytest.ini").write_text("[pytest]\nmarkers =\n    regression: pins a bug\n")
    for rel, body in {**WORKSPACE_FILES, **(base_files or {})}.items():
        (api / rel).parent.mkdir(parents=True, exist_ok=True)
        (api / rel).write_text(body)
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "base")
    (api / "app" / "y.py").write_text("Y = 1\nX = 2\n")
    for rel, body in head_files.items():
        (api / rel).parent.mkdir(parents=True, exist_ok=True)
        (api / rel).write_text(body)
    for rel in dropped:
        (api / rel).unlink()
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "head")
    return root


def _prove_on_base(
    tmp_path: Path, root: Path, path_prefix: str = "", uv_stub: str = UV_STUB, **env: str
) -> tuple[subprocess.CompletedProcess[str], int]:
    """Run regression-proof against HEAD~1 with a real pytest; return the run and its pytest starts."""
    venv_bin = root / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "python").write_text(COUNTING_PYTHON)
    (venv_bin / "python").chmod(0o755)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(uv_stub)
    (bin_dir / "uv").chmod(0o755)
    starts = tmp_path / "pytest-starts"
    result = subprocess.run(
        ["bash", str(root / "scripts" / "ci" / "pytest.sh"), "regression-proof", "HEAD~1"],
        cwd=root,
        env={
            **os.environ,
            **env,
            "PATH": f"{path_prefix}{bin_dir}:{os.environ['PATH']}",
            "PYTEST_STARTS": str(starts),
        },
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return result, len(starts.read_text().splitlines()) if starts.exists() else 0


def _locations(verdict: dict[str, object]) -> list[tuple[object, object]]:
    findings = verdict["findings"]
    assert isinstance(findings, list)
    return [(f["file"], f["line"]) for f in cast("list[dict[str, object]]", findings)]


def test_regression_proof_names_a_conftest_that_imports_what_nobody_has(tmp_path: Path) -> None:
    """Run 44942765526: a head-only conftest import aborted the base run with exit 4, reported causeless."""
    root = _base_and_head(
        tmp_path,
        {
            "tests/contracts/conftest.py": "from app.y import NOWHERE\n",
            "tests/contracts/test_c.py": PROVEN_ON_BASE,
        },
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 1, result.stdout + result.stderr
    verdict = _verdicts(tmp_path)["regression-proof"]
    assert verdict["status"] == "fail"
    assert verdict["summary"] == (
        "cannot run on base — apps/api/tests/contracts/conftest.py: "
        "ImportError: cannot import name 'NOWHERE' from 'app.y' (app/y.py)"
    ), verdict
    assert _locations(verdict) == [("apps/api/tests/contracts/conftest.py", 1)]
    assert "::error file=apps/api/tests/contracts/conftest.py,line=1::" in result.stdout


# The support of a PR that replaces a part of the product: its conftest needs what only the PR has.
AHEAD = "from app.y import X\n"
PASSES_ON_BASE = (
    "import pytest\n\nfrom app import y\n\n\n@pytest.mark.regression\n"
    "def test_pins_nothing():\n    assert y.Y == 1\n"
)


def test_regression_proof_runs_a_test_with_the_bases_support_when_the_prs_conftest_is_ahead(
    tmp_path: Path,
) -> None:
    """One import of new code in the root conftest, and no test of the whole suite could be proven."""
    root = _base_and_head(
        tmp_path,
        {
            "app/fresh.py": "Z = 1\n",
            "tests/conftest.py": AHEAD,
            "tests/unit/test_red.py": PROVEN_ON_BASE.replace("test_pins_x()", "test_red(ready)"),
            "tests/unit/test_new_code.py": _unimportable_on_base("from app import fresh"),
        },
        base_files={
            "tests/conftest.py": (
                "import pytest\n\n\n@pytest.fixture\ndef ready():\n    return True\n"
            )
        },
    )
    result, starts = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    # By its assertion, with the base's fixture; the other has nothing on base to run against.
    assert "FAILED tests.unit.test_red::test_red" in result.stdout
    assert _verdicts(tmp_path)["regression-proof"]["summary"] == (
        "1 regression test(s) fail on base as required; "
        "apps/api/tests/unit/test_new_code.py fails on base: imports fresh, which this PR adds"
    )
    # The start the conftest stopped, one that only collects, one that runs what could be.
    assert starts == 3


def test_regression_proof_still_rejects_a_test_that_passes_on_base_under_a_conftest_that_is_ahead(
    tmp_path: Path,
) -> None:
    """What the conftest needs excuses no test under it."""
    root = _base_and_head(
        tmp_path,
        {
            "tests/conftest.py": AHEAD,
            "tests/unit/test_red.py": PROVEN_ON_BASE,
            "tests/unit/test_green.py": PASSES_ON_BASE,
            "tests/unit/test_gone.py": _unimportable_on_base("from app.y import NOWHERE"),
        },
        base_files={"tests/conftest.py": ""},
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 1, result.stdout + result.stderr
    verdict = _verdicts(tmp_path)["regression-proof"]
    assert "1 regression test(s) PASS on base instead of failing" in str(verdict["summary"])
    assert "tests.unit.test_green::test_pins_nothing" in result.stdout
    assert ("apps/api/tests/unit/test_gone.py", 2) in _locations(verdict)


def test_regression_proof_gives_a_stand_in_the_support_it_was_written_against(
    tmp_path: Path,
) -> None:
    """The base's conftest takes a helper by a name the PR no longer has, and one from a file it deleted."""
    root = _base_and_head(
        tmp_path,
        {
            "tests/conftest.py": AHEAD + "from tests.helpers import renamed\n",
            "tests/helpers.py": "renamed = 1\n",
            "tests/unit/test_red.py": PROVEN_ON_BASE,
        },
        base_files={
            "tests/__init__.py": "",
            "tests/conftest.py": "from tests.helpers import helper\nimport tests.dropped\n",
            "tests/helpers.py": "helper = 1\n",
            "tests/dropped.py": "",
        },
        dropped=["tests/dropped.py"],
    )
    result, starts = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "FAILED tests.unit.test_red::test_pins_x" in result.stdout
    assert "stands in for 3 test support file(s)" in result.stdout
    assert starts == 1


def test_regression_proof_reads_what_a_module_needs_when_its_support_breaks_first(
    tmp_path: Path,
) -> None:
    """A fake repository of the PR's could not be declared on base, before the new module was reached."""
    root = _base_and_head(
        tmp_path,
        {
            "app/parts/fresh.py": "Z = 1\n",
            "tests/fakes.py": "from app import y\n\nassert y.Y != 1 or hasattr(y, 'X')\n",
            "tests/unit/test_both.py": _unimportable_on_base(
                "import tests.fakes\nfrom app.parts import fresh"
            ),
        },
        base_files={"tests/__init__.py": ""},
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _verdicts(tmp_path)["regression-proof"]["summary"] == (
        "apps/api/tests/unit/test_both.py fails on base: imports fresh, which this PR adds"
    )


def test_regression_proof_keeps_the_prs_support_outside_a_conftest_that_is_ahead(
    tmp_path: Path,
) -> None:
    uses_new_fixture = PROVEN_ON_BASE.replace("test_pins_x()", "test_other(new_fixture)")
    root = _base_and_head(
        tmp_path,
        {
            "tests/contracts/conftest.py": AHEAD,
            "tests/contracts/test_c.py": PROVEN_ON_BASE,
            "tests/unit/conftest.py": (
                "import pytest\n\n\n@pytest.fixture\ndef new_fixture():\n    return 1\n"
            ),
            "tests/unit/test_u.py": uses_new_fixture,
        },
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "FAILED tests.contracts.test_c::test_pins_x" in result.stdout
    assert "FAILED tests.unit.test_u::test_other" in result.stdout


@pytest.mark.parametrize(("seam", "status"), [("X", "pass"), ("NOWHERE", "fail")])
def test_regression_proof_counts_a_setup_that_replaces_code_the_pr_adds(
    tmp_path: Path, seam: str, status: str
) -> None:
    """A fixture that cannot find what it stands in for is an import by another name."""
    root = _base_and_head(
        tmp_path,
        {
            "tests/unit/test_seam.py": (
                "from unittest.mock import patch\n\nimport pytest\n\n\n"
                f"@pytest.fixture\ndef seam():\n    with patch('app.y.{seam}') as it:\n"
                "        yield it\n\n\n"
                "@pytest.mark.regression\ndef test_calls_it(seam):\n    assert True\n"
            )
        },
    )
    result, _ = _prove_on_base(tmp_path, root)

    verdict = _verdicts(tmp_path)["regression-proof"]
    assert verdict["status"] == status, result.stdout + result.stderr
    if status == "pass":
        assert "its setup needs X, which this PR adds" in str(verdict["summary"])


@pytest.mark.parametrize(
    ("helper", "status"), [(AHEAD + "make = X\n", "pass"), ("make = 1\n", "fail")]
)
def test_regression_proof_counts_new_support_only_for_the_product_code_it_is_for(
    tmp_path: Path, helper: str, status: str
) -> None:
    """A test that lacks only a helper on base says nothing of the product there."""
    root = _base_and_head(
        tmp_path,
        {
            "tests/conftest.py": AHEAD,
            "tests/factories.py": helper,
            "tests/unit/test_made.py": _unimportable_on_base("from tests.factories import make"),
        },
        base_files={"tests/__init__.py": "", "tests/conftest.py": "", "tests/factories.py": ""},
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert _verdicts(tmp_path)["regression-proof"]["status"] == status, result.stdout


def test_regression_proof_still_proves_the_sibling_of_an_unimportable_module(
    tmp_path: Path,
) -> None:
    root = _base_and_head(
        tmp_path,
        {
            "tests/unit/test_a.py": "from app.y import NOWHERE\n\n" + PROVEN_ON_BASE,
            "tests/unit/test_b.py": PROVEN_ON_BASE,
        },
    )
    result, starts = _prove_on_base(tmp_path, root)

    assert result.returncode == 1, result.stdout + result.stderr
    verdict = _verdicts(tmp_path)["regression-proof"]
    assert verdict["status"] == "fail"
    assert _locations(verdict) == [("apps/api/tests/unit/test_a.py", 1)], verdict
    assert str(verdict["summary"]).startswith(
        "cannot run on base — apps/api/tests/unit/test_a.py: "
    )
    assert "FAILED tests.unit.test_b::test_pins_x" in result.stdout
    # the one run that hit the collection error, then one run per test file
    assert starts == 1 + 2


def _unimportable_on_base(imports: str) -> str:
    return f"import pytest\n{imports}\n\n\n@pytest.mark.regression\ndef test_pins_it():\n    assert True\n"


def test_regression_proof_counts_an_import_of_a_name_the_pr_adds_as_failing_on_base(
    tmp_path: Path,
) -> None:
    """Batch 32: `cannot import name 'TELL_TASK' from 'app.constants.notifications'` was rejected."""
    root = _base_and_head(
        tmp_path,
        {
            "app/constants/notifications.py": "OTHER = 1\nTELL_TASK = 'tell'\n",
            "tests/unit/test_tell.py": _unimportable_on_base(
                "from app.constants.notifications import TELL_TASK"
            ),
        },
        base_files={
            "app/constants/__init__.py": "",
            "app/constants/notifications.py": "OTHER = 1\n",
        },
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    verdict = _verdicts(tmp_path)["regression-proof"]
    assert verdict["status"] == "pass"
    assert verdict["summary"] == (
        "apps/api/tests/unit/test_tell.py fails on base: imports TELL_TASK, which this PR adds"
    )


def test_regression_proof_counts_an_import_of_a_module_the_pr_adds_as_failing_on_base(
    tmp_path: Path,
) -> None:
    root = _base_and_head(
        tmp_path,
        {
            "app/fresh.py": "Z = 1\n",
            "tests/unit/test_fresh.py": _unimportable_on_base("from app import fresh"),
        },
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "imports fresh, which this PR adds" in str(
        _verdicts(tmp_path)["regression-proof"]["summary"]
    )


def test_regression_proof_counts_an_import_of_a_name_the_pr_adds_to_libs_shared(
    tmp_path: Path,
) -> None:
    """`shared.py.…` lives under libs, a second importable root beside apps/api."""
    root = _base_and_head(
        tmp_path,
        {
            "../../libs/shared/py/consts.py": "OTHER = 1\nSHARED_NEW = 2\n",
            "tests/unit/test_shared.py": _unimportable_on_base(
                "from shared.py.consts import SHARED_NEW"
            ),
        },
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "imports SHARED_NEW, which this PR adds" in str(
        _verdicts(tmp_path)["regression-proof"]["summary"]
    )


def test_regression_proof_still_rejects_an_import_of_a_name_the_pr_does_not_add(
    tmp_path: Path,
) -> None:
    root = _base_and_head(
        tmp_path,
        {"tests/unit/test_gone.py": _unimportable_on_base("from app.y import NOWHERE")},
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 1, result.stdout + result.stderr
    verdict = _verdicts(tmp_path)["regression-proof"]
    assert verdict["status"] == "fail"
    assert str(verdict["summary"]).startswith(
        "cannot run on base — apps/api/tests/unit/test_gone.py: "
    )


def test_regression_proof_still_rejects_a_missing_third_party_package(tmp_path: Path) -> None:
    root = _base_and_head(
        tmp_path,
        {"tests/unit/test_pkg.py": _unimportable_on_base("import no_such_package_anywhere")},
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 1, result.stdout + result.stderr
    assert _verdicts(tmp_path)["regression-proof"]["status"] == "fail"


def test_regression_proof_boots_the_base_app_with_the_base_offline_env(tmp_path: Path) -> None:
    """The Postgres PR dropped MONGO_DB from offline_env; the base's Settings still required it."""
    root = _base_and_head(
        tmp_path,
        {"tests/offline_env.py": "", "tests/unit/test_a.py": PROVEN_ON_BASE},
        base_files={
            "app/y.py": "import os\n\nREQUIRED = os.environ['BASE_SETTING']\nY = 1\n",
            "tests/__init__.py": "",
            "tests/offline_env.py": "import os\n\nos.environ.setdefault('BASE_SETTING', 'x')\n",
            "tests/conftest.py": "import tests.offline_env  # noqa: F401\n",
        },
    )
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _verdicts(tmp_path)["regression-proof"]["status"] == "pass"


BASE_LOCK_UV_STUB = f"""\
#!/usr/bin/env bash
if [ "$2" = "--no-project" ]; then shift 2; exec {sys.executable} "$@"; fi
if [ "$1" = "sync" ] && [ "$2" = "--frozen" ]; then
  mkdir -p .venv/bin .venv/site
  echo "BASE_DEP = 1" > .venv/site/basedep.py
  printf '#!/usr/bin/env bash\\nexport PYTHONPATH="%s/.venv/site:$PYTHONPATH"\\nexec {sys.executable} "$@"\\n' "$PWD" > .venv/bin/python
  chmod +x .venv/bin/python
  exit 0
fi
exit 2
"""


def test_regression_proof_runs_the_base_in_the_venv_its_own_lock_installs(
    tmp_path: Path,
) -> None:
    """The Postgres PR dropped motor from uv.lock; the base app still imported it from the head's venv."""
    root = _base_and_head(
        tmp_path,
        {"../../uv.lock": "head lock\n", "tests/unit/test_a.py": PROVEN_ON_BASE},
        base_files={"../../uv.lock": "base lock\n", "app/y.py": "import basedep\n\nY = 1\n"},
    )
    result, _ = _prove_on_base(tmp_path, root, uv_stub=BASE_LOCK_UV_STUB)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _verdicts(tmp_path)["regression-proof"]["status"] == "pass"


RECORDING_LOCK_UV_STUB = f"""\
#!/usr/bin/env bash
if [ "$2" = "--no-project" ]; then shift 2; exec {sys.executable} "$@"; fi
if [ "$1" = "sync" ]; then
  echo "$*" >> "$UV_CALLS"
  mkdir -p .venv/bin
  printf '#!/usr/bin/env bash\\nif [ "$1 $2" = "-m playwright" ]; then echo "$0 $*" >> "$BROWSER_CALLS"; exit 0; fi\\nexec {sys.executable} "$@"\\n' > .venv/bin/python
  chmod +x .venv/bin/python
  exit 0
fi
exit 2
"""


def test_regression_proof_syncs_no_base_venv_when_no_regression_test_is_new(
    tmp_path: Path,
) -> None:
    """The sync ran before the selection, so a diff with nothing to prove still paid for it."""
    root = _base_and_head(
        tmp_path,
        {
            "../../uv.lock": "head lock\n",
            "tests/unit/test_a.py": "def test_a():\n    assert True\n",
        },
        base_files={"../../uv.lock": "base lock\n"},
    )
    calls = tmp_path / "uv-calls"
    result, _ = _prove_on_base(tmp_path, root, uv_stub=RECORDING_LOCK_UV_STUB, UV_CALLS=str(calls))

    assert result.returncode == 0, result.stdout + result.stderr
    assert _verdicts(tmp_path)["regression-proof"]["status"] == "skip"
    assert not calls.exists(), calls.read_text()


def test_regression_proof_reads_a_moved_test_file_against_its_base_copy(tmp_path: Path) -> None:
    """A module rename moved its regression tests into a file under half like the old one.

    git's default 50% rename cut missed it, so every moved regression test read as new and the
    lane tried to prove it on a base that cannot import the renamed module.
    """
    pinned = "import pytest\n\n\n@pytest.mark.regression\ndef test_bug():\n    assert True\n"
    added = "".join(f"\n\ndef test_new_{n}():\n    assert {n} == {n}\n" for n in range(2))
    root = _base_and_head(
        tmp_path,
        {"tests/test_reader.py": pinned + added},
        base_files={"tests/test_extract.py": pinned},
    )
    (root / "apps" / "api" / "tests" / "test_extract.py").unlink()
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qa", "--amend", "--no-edit")
    result, _ = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _verdicts(tmp_path)["regression-proof"]["status"] == "skip"


def test_regression_proof_installs_the_base_playwrights_chromium_for_a_render_test(
    tmp_path: Path,
) -> None:
    """A base on another Playwright lacked its Chromium, and the launch failure read as proof."""
    root = _base_and_head(
        tmp_path,
        {"../../uv.lock": "head lock\n", "tests/integration/render/test_a.py": PROVEN_ON_BASE},
        base_files={"../../uv.lock": "base lock\n"},
    )
    browser_calls = tmp_path / "browser-calls"
    result, _ = _prove_on_base(
        tmp_path,
        root,
        uv_stub=RECORDING_LOCK_UV_STUB,
        UV_CALLS=str(tmp_path / "uv-calls"),
        BROWSER_CALLS=str(browser_calls),
    )

    assert result.returncode == 0, result.stdout + result.stderr
    [call] = browser_calls.read_text().splitlines()
    assert "-m playwright install chromium-headless-shell" in call, call
    assert call.split()[0].endswith("/.venv/bin/python"), call
    assert not call.startswith(str(root / ".venv")), call


GREEN_ON_BASE = (
    "import pytest\n\nfrom app import y\n\n\n@pytest.mark.regression\n"
    "def test_pins_y():\n    assert y.Y == 1\n"
)


def test_regression_proof_does_not_reprove_a_marked_test_whose_file_only_moved(
    tmp_path: Path,
) -> None:
    """A moved test file keeps the marks it had: they were proven when they were added."""
    root = _base_and_head(tmp_path, {})
    api = root / "apps" / "api"
    (api / "tests" / "unit").mkdir(parents=True)
    (api / "tests" / "unit" / "test_old.py").write_text(GREEN_ON_BASE)
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "marked")
    (api / "tests" / "unit" / "moved").mkdir()
    _git(root, "mv", "apps/api/tests/unit/test_old.py", "apps/api/tests/unit/moved/test_new.py")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "move")

    result, starts = _prove_on_base(tmp_path, root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _verdicts(tmp_path)["regression-proof"]["status"] == "skip"
    assert starts == 0


PNPM_STUB = """#!/usr/bin/env bash
echo "$PWD $*" >> "$PNPM_CALLS"
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--dir" ]; then mkdir -p "$2/node_modules/.bin" && touch "$2/node_modules/.bin/tsx"; fi
  shift
done
"""

# The bridge e2e's CLI fixture: on a base worktree with no node_modules it ERRORS at setup.
NEEDS_NODE_ON_BASE = (
    "from pathlib import Path\n\nimport pytest\n\nfrom app import y\n\n\n"
    "@pytest.fixture\ndef cli():\n    return Path('../../node_modules/.bin/tsx').read_text()\n\n\n"
    "@pytest.mark.regression\ndef test_pins_x(cli):\n    assert hasattr(y, 'X')\n"
)


def test_regression_proof_installs_the_base_node_modules_when_the_checkout_has_them(
    tmp_path: Path,
) -> None:
    """Run 45456295720: the bridge e2e found no tsx in the bare base worktree and ERRORED."""
    root = _base_and_head(tmp_path, {"tests/integration/test_cli.py": NEEDS_NODE_ON_BASE})
    (root / "node_modules").mkdir()
    (root / "node_modules" / ".modules.yaml").write_text("storeDir: /store/v10\n")
    pnpm_bin = tmp_path / "pnpm-bin"
    pnpm_bin.mkdir()
    (pnpm_bin / "pnpm").write_text(PNPM_STUB)
    (pnpm_bin / "pnpm").chmod(0o755)
    calls = tmp_path / "pnpm-calls"
    result, _ = _prove_on_base(tmp_path, root, f"{pnpm_bin}:", PNPM_CALLS=str(calls))

    assert result.returncode == 0, result.stdout + result.stderr
    assert _verdicts(tmp_path)["regression-proof"]["status"] == "pass"
    [call] = calls.read_text().splitlines()
    assert "install --frozen-lockfile --prefer-offline --store-dir /store/v10" in call, call


def _files(root: Path, test_files: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(root / "scripts" / "ci" / "pytest.sh"), "files", "--validate-only"],
        cwd=root,
        env={**os.environ, "TEST_FILES": test_files},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize("test_files", ["tests/test_x.py", "apps/api/tests/test_x.py", "tests"])
def test_files_accepts_paths_under_apps_api_tests_with_either_prefix(
    tmp_path: Path, test_files: str
) -> None:
    result = _files(_repo(tmp_path), test_files)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "test-remote: 1 path(s)" in result.stdout


@pytest.mark.parametrize(
    "test_files",
    [
        "",
        "tests/missing.py",
        "tests/../pytest.ini",
        "tests/test_x.py;id",
        "tests/test_x.py::test_x",
        "tests/*.py",
        "-k=x",
        "scripts/ci/pytest.sh",
        "tests/test_x.py $(id)",
    ],
)
def test_files_refuses_anything_that_is_not_an_existing_test_path(
    tmp_path: Path, test_files: str
) -> None:
    """The list reaches pytest as arguments, so a flag, node id or glob must fail loudly."""
    result = _files(_repo(tmp_path), test_files)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "test-remote" in result.stderr
