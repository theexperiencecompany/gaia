"""ci.yml must still run every Python suite that exists.

Two suites were dropped silently when the `test-python-coverage` job was
removed: `libs/shared/py/tests` and the schemathesis contract fuzz (now a manual
run by decision, still pinned below). Nothing
went red — the job that ran them simply stopped existing, and a suite that no
longer runs looks exactly like a suite with no failures.

That is the failure mode these tests exist to make impossible: a test file can
only stop running here by someone editing THIS file, which a reviewer sees.
"""

from __future__ import annotations

import configparser
import json
from pathlib import Path
import re
import subprocess
from typing import Any

from doc_shape import mapping, sequence
from lib import test_slices
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
SLICES_FILE = REPO_ROOT / "scripts" / "ci" / "lib" / "test-slices.json"
PYTEST_SH = REPO_ROOT / "scripts" / "ci" / "pytest.sh"


@pytest.fixture(scope="module")
def workflow() -> dict[str, Any]:
    return mapping(yaml.safe_load(CI_YML.read_text()))


@pytest.fixture(scope="module")
def test_python(workflow: dict[str, Any]) -> dict[str, Any]:
    return mapping(workflow["jobs"]["test-python"])


@pytest.fixture(scope="module")
def slices() -> list[dict[str, Any]]:
    return sequence(mapping(json.loads(SLICES_FILE.read_text()))["slices"])


def _step_running(job: dict[str, Any], command: str) -> dict[str, Any]:
    (step,) = [s for s in job["steps"] if command in str(s.get("run", ""))]
    return mapping(step)


def test_the_matrix_is_the_shared_slice_file(workflow: dict[str, Any]) -> None:
    # One definition: an inline matrix is a second copy, and it drifts silently.
    for job, key in (("test-python", "python_slices"), ("test-python-engines", "engine_slices")):
        matrix = workflow["jobs"][job]["strategy"]["matrix"]["slice"]
        assert matrix == f"${{{{ fromJSON(needs.detect.outputs.{key}) }}}}"
        detect = workflow["jobs"]["detect"]
        assert detect["outputs"][key] == f"${{{{ steps.slices.outputs.{key} }}}}"
    assert detect["outputs"]["slice_defs"] == "${{ steps.slices.outputs.slice_defs }}"
    step = next(s for s in detect["steps"] if s.get("id") == "slices")
    assert step["run"].startswith("bash scripts/ci/pytest.sh slices")


def test_pytest_sh_publishes_exactly_the_slice_file_split_by_engine_need(
    slices: list[dict[str, Any]],
) -> None:
    lines = subprocess.run(
        ["bash", str(PYTEST_SH), "slices"], check=True, capture_output=True, text=True
    ).stdout.splitlines()
    published = {
        key: json.loads(payload) for key, _, payload in (line.partition("=") for line in lines)
    }
    defs = published.pop("slice_defs")
    assert published == {
        "python_slices": [s["name"] for s in slices if s["engines"] == "false"],
        "engine_slices": [s["name"] for s in slices if s["engines"] == "true"],
    }
    assert list(defs) == [s["name"] for s in slices]
    # A pooled slice's folders come out as its share of the files; nothing else changes.
    for entry in slices:
        planned = defs[entry["name"]]
        assert planned == ({**entry, "paths": planned["paths"]} if "pool" in entry else entry)


def test_the_planned_pools_run_exactly_the_files_their_folders_hold(
    slices: list[dict[str, Any]],
) -> None:
    lines = subprocess.run(
        ["bash", str(PYTEST_SH), "slices"], check=True, capture_output=True, text=True
    ).stdout.splitlines()
    defs = json.loads(dict(line.split("=", 1) for line in lines)["slice_defs"])
    api_dir = REPO_ROOT / "apps" / "api"
    for pool in ("unit", "contracts"):
        members = [s for s in slices if s.get("pool") == pool]
        assert len(members) > 1
        held = sorted(
            path.relative_to(api_dir).as_posix()
            for root in members[0]["paths"].split()
            for path in (api_dir / root).rglob("test_*.py")
        )
        planned = sorted(p for s in members for p in defs[s["name"]]["paths"].split())
        assert planned == held


def test_the_timings_download_runs_behind_detect_and_is_waited_for_before_the_plan(
    workflow: dict[str, Any],
) -> None:
    # Every job waits for detect, so a download in the foreground lengthens the whole run.
    steps = workflow["jobs"]["detect"]["steps"]
    (fetch,) = [s for s in steps if s.get("run") == "bash scripts/ci/pytest.sh timings"]
    (wait,) = [s for s in steps if s.get("wait") == fetch["id"]]
    (plan,) = [s for s in steps if s.get("id") == "slices"]
    assert fetch["background"] is True
    assert fetch["env"]["TEST_TIMINGS_DIR"] == plan["env"]["TEST_TIMINGS_DIR"]
    assert steps.index(fetch) < steps.index(wait) == steps.index(plan) - 1


def test_every_slice_of_a_pool_uploads_its_timings(test_python: dict[str, Any]) -> None:
    (upload,) = [
        s
        for s in test_python["steps"]
        if str(s.get("with", {}).get("name")).startswith("test-timings-")
    ]
    assert upload["with"]["name"] == "test-timings-${{ matrix.slice }}"
    assert upload["with"]["path"] == "${{ runner.temp }}/test-timings-${{ matrix.slice }}.json"
    assert "env.SLICE_POOL != ''" in upload["if"]
    assert '--timings "$SCRATCH/test-timings-$SLICE.json"' in PYTEST_SH.read_text()
    steps = test_python["steps"]
    assert steps.index(upload) > steps.index(_step_running(test_python, "pytest.sh slice"))


def test_the_engine_slices_wait_on_the_engine_build_and_no_other_slice_does(
    workflow: dict[str, Any],
) -> None:
    # A cold Obscura build is tens of minutes: inside a slice's cap it timed the
    # browser slice out before it tested anything, and as a need of every slice
    # it would hold the unit slices behind it.
    jobs = workflow["jobs"]
    assert "obscura-bin" in jobs["test-python-engines"]["needs"]
    assert "obscura-bin" not in jobs["test-python"]["needs"]
    assert jobs["test-python-engines"]["steps"] is jobs["test-python"]["steps"]
    assert jobs["obscura-bin"]["timeout-minutes"] >= 60


def test_the_gaia_shared_suite_still_runs(
    test_python: dict[str, Any], slices: list[dict[str, Any]]
) -> None:
    # gaia-shared is imported by the API; its tests had their own step in the
    # retired coverage job and went with it.
    step = _step_running(test_python, "pytest.sh shared-suite")
    assert step["if"] == "contains(env.SLICE_AFTER, 'shared-suite')"
    assert any("shared-suite" in s["after"] for s in slices), "no slice runs the shared suite"
    assert "../../libs/shared/py/tests" in PYTEST_SH.read_text()


def test_no_slice_reaches_outside_apps_api(slices: list[dict[str, Any]]) -> None:
    # The general form of the rule above: every slice path stays inside the
    # tree that owns pytest.ini, so rootdir is stable for every slice.
    for entry in slices:
        for path in entry["paths"].split():
            assert not path.startswith(".."), (
                f"slice {entry['name']}: {path} escapes apps/api and moves pytest's rootdir"
            )


def test_every_slice_path_exists(slices: list[dict[str, Any]]) -> None:
    # A path that no longer exists collects nothing; pytest errors on a bad
    # positional, but an --ignore'd or renamed tree can go quiet instead.
    api = REPO_ROOT / "apps" / "api"
    for entry in slices:
        for path in entry["paths"].split():
            assert (api / path).exists(), f"slice {entry['name']}: {path} does not exist"


def _steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    return sequence(job["steps"])


def test_the_schemathesis_contract_fuzz_is_a_manual_run(test_python: dict[str, Any]) -> None:
    # It cannot ride inside a slice: the slice runs deselect `-m schemathesis`,
    # and it needs a real server, serially. So it is its own step, run only by a
    # dispatch asking for it, and this is what notices if it disappears.
    step = _step_running(test_python, "pytest.sh contract-fuzz")
    assert step["if"] == (
        "github.event_name == 'workflow_dispatch' && inputs.contract_fuzz"
        " && matrix.slice == 'integration'"
    )
    script = PYTEST_SH.read_text()
    fuzz = script[script.index("cmd_contract_fuzz() {") :]
    fuzz = fuzz[: fuzz.index("\n}\n")]
    assert "USE_REAL_SERVICES=1" in fuzz, "the fuzz must run against real services"
    assert "test_schemathesis.py" in fuzz
    assert "-m schemathesis" in fuzz


def test_no_slice_runs_the_contract_fuzz_in_the_queue(
    slices: list[dict[str, Any]], workflow: dict[str, Any]
) -> None:
    assert not [s["name"] for s in slices if "contract-fuzz" in s["after"]], (
        "a slice `after` entry runs on every merge group; the fuzz is a manual run"
    )
    # PyYAML reads the bare `on` key as boolean True
    triggers = mapping(next(v for k, v in workflow.items() if k in (True, "on")))
    assert "contract_fuzz" in triggers["workflow_dispatch"]["inputs"]
    integration = next(s for s in slices if s["name"] == "integration")
    assert integration["services"] == "true", "the fuzz boots a real server and needs services"


def test_the_slices_still_deselect_schemathesis(test_python: dict[str, Any]) -> None:
    # The control for the test above: if the slices ever stopped deselecting
    # it, the separate step would be redundant rather than load-bearing, and
    # this file would be asserting something that no longer matters.
    # pytest.ini's addopts is the one place it is deselected; a slice that set
    # its own -m or addopts would silently drop it.
    slice_step = [s for s in _steps(test_python) if "pytest.sh slice" in str(s.get("run", ""))]
    assert slice_step, "no step runs the slice"
    ini = configparser.ConfigParser()
    ini.read(REPO_ROOT / "apps" / "api" / "pytest.ini")
    assert "not schemathesis" in ini["pytest"]["addopts"]
    script = (REPO_ROOT / "scripts" / "ci" / "pytest.sh").read_text()
    cmd_slice = script[
        script.index("cmd_slice() {") : script.index("\n}\n", script.index("cmd_slice() {"))
    ]
    assert not re.search(r"addopts|\s-m\s", cmd_slice)


def test_the_quality_gate_requires_the_job_that_runs_them(workflow: dict[str, Any]) -> None:
    # Both suites now live in test-python. That is only worth anything if the
    # branch-protection target fails when test-python does.
    gate = workflow["jobs"]["quality-gate"]
    assert "test-python" in gate["needs"]


# Test trees that never run in a CI slice, and why. Anything else outside every
# slice is a directory someone added that CI silently never runs.
OUTSIDE_THE_SLICES = {
    "tests/composio/": "live Composio accounts; `nx run api:test:composio`",
    "tests/model_onboarding/": "live model providers; deselected by -m in every slice",
    "tests/connector_runners/": "live E2B and local docker; deselected by -m in every slice",
}


def test_every_api_test_file_runs_in_a_slice() -> None:
    slices = test_slices.load()
    listed = subprocess.run(
        ["git", "ls-files", "apps/api/tests"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    tests = [
        p.removeprefix("apps/api/")
        for p in listed
        if Path(p).name.startswith("test_") and p.endswith(".py")
    ]
    orphans = [
        t
        for t in tests
        if not t.startswith(tuple(OUTSIDE_THE_SLICES)) and not any(s.owns(t) for s in slices)
    ]
    assert orphans == [], "no test-slices.json slice runs these; add their directory to one"
