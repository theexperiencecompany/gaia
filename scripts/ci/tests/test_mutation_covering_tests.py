"""Which tests mutmut runs, before the mutants and on each one."""

from __future__ import annotations

from pathlib import Path
import shutil
import time

import mutation
import pytest

TESTS = """\
import os
from pathlib import Path

from app.m import double

LOG = Path(os.environ["RUN_LOG"])


def _ran(name):
    with LOG.open("a") as log:
        log.write(f"{name} {os.environ['MUTANT_UNDER_TEST']}\\n")


def test_bystander():
    _ran("bystander")


def test_reaches_the_function():
    _ran("covering")
    assert double(3) == 6
"""


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    for tree in ("app", "tests/_harness", "scripts"):
        (tmp_path / tree).mkdir(parents=True)
    for package in ("app", "tests", "tests/_harness"):
        (tmp_path / package / "__init__.py").write_text("")
    shutil.copy(mutation.API_ROOT / "tests/_harness/forks.py", tmp_path / "tests/_harness/forks.py")
    (tmp_path / "app/m.py").write_text("def double(value):\n    return value * 2\n")
    (tmp_path / "tests/test_m.py").write_text(TESTS)
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nmarkers =\n    composio\n    model_onboarding\n    schemathesis\n"
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "tiny"\n')
    return tmp_path


def _request(name: str) -> mutation.ModuleRequest:
    return mutation.ModuleRequest(
        module=f"app/{name}.py",
        testfiles=(f"tests/test_{name}.py",),
        ranges="[[2,2]]",
        scope="[[2,2]]",
    )


@pytest.mark.parametrize("workers", ["1", "3"])
def test_a_test_that_reaches_no_mutant_runs_once(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workers: str
) -> None:
    request = _request("m")
    mutation.configure_mutmut([request], workspace)
    log = tmp_path / "ran.log"
    monkeypatch.setenv("RUN_LOG", str(log))
    monkeypatch.setenv("MUTMUT_MAX_CHILDREN", workers)
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)

    rc, output = mutation.run_mutmut(
        [request], mutation.venv_python(), workspace, time.monotonic() + 90
    )

    assert rc == 0, output
    ran = [line.split(" ", 1) for line in log.read_text().splitlines()]
    assert [mutant for name, mutant in ran if name == "bystander"] == ["stats"]
    covering = [mutant for name, mutant in ran if name == "covering"]
    assert covering[:2] == ["stats", ""]
    # A worker takes it once per pass, then the forced fail runs here.
    assert covering[2] == "fail"
    assert covering[3:]
    assert all("__mutmut_" in mutant for mutant in covering[3:])


def test_a_batch_judges_each_module_by_its_own_tests_alone(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A neighbour's test that kills a mutant would hide a survivor the lane then ejects the PR for."""
    (workspace / "app/m.py").write_text("def double(value):\n    return value * 2\n")
    (workspace / "app/n.py").write_text("def triple(value):\n    return value * 3\n")
    (workspace / "tests/test_m.py").write_text(
        "from app.m import double\n\n\ndef test_weak():\n    double(3)\n"
    )
    (workspace / "tests/test_n.py").write_text(
        "from app.m import double\nfrom app.n import triple\n\n\n"
        "def test_strong():\n    assert (double(3), triple(3)) == (6, 9)\n"
    )
    requests = [_request("m"), _request("n")]
    mutation.configure_mutmut(requests, workspace)
    monkeypatch.setenv("MUTMUT_MAX_CHILDREN", "2")
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)

    rc, output = mutation.run_mutmut(
        requests, mutation.venv_python(), workspace, time.monotonic() + 90
    )

    assert rc == 0, output
    results = mutation.read_results(mutation.venv_python(), workspace)
    assert not isinstance(results, mutation.Outcome)
    judged = {(str(name).rpartition(".")[0], status) for name, status in results}
    assert judged == {("app.m", "survived"), ("app.n", "killed")}
