"""Which tests mutmut runs, before the mutants and on each one."""

from __future__ import annotations

import json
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


FUNCTIONS = """\
def near(value):
    return value * 2


def far(value):
    return value * 3


def untested(value):
    return value * 4
"""


@pytest.fixture
def checkout(
    workspace: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Stand the workspace in for apps/api, with a module two test files reach; return a workdir."""
    (workspace / "app/m.py").write_text(FUNCTIONS)
    (workspace / "tests/test_m.py").write_text(
        "from app.m import far, near\n\n\ndef test_near():\n    far(1)\n    assert near(3) == 6\n"
    )
    monkeypatch.setattr(mutation, "API_ROOT", workspace)
    monkeypatch.setenv("MUTMUT_MAX_CHILDREN", "2")
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    return tmp_path_factory.mktemp("work") / "tree"


@pytest.mark.parametrize(("far_is", "status"), [("9", "pass"), ("far(3)", "survivors")])
def test_the_nearest_tests_settle_what_they_kill_and_every_test_judges_the_rest(
    workspace: Path, checkout: Path, tmp_path: Path, far_is: str, status: str
) -> None:
    """Six in seven mapped tests of a database module reach no mutant, and cost most of its time."""
    (workspace / "tests/test_all.py").write_text(
        f"from app.m import far\n\n\ndef test_far():\n    assert far(3) == {far_is}\n"
    )
    venv = mutation.venv_python()
    records = tmp_path / "records"
    records.mkdir()
    request = mutation.ModuleRequest(
        "app/m.py", ("tests/test_all.py", "tests/test_m.py"), "[[1,10]]", "[[1,10]]"
    )

    (rest,) = mutation.settle_nearest([request], venv, checkout, records)

    # Only near() is settled: far() survived the nearest test, and nothing reaches untested().
    assert rest.scope == "[[3,10]]"
    assert rest.testfiles == request.testfiles
    assert not list(records.iterdir())

    assert mutation.mutate_batch([rest], venv, checkout, records) == []
    (record,) = records.iterdir()
    assert json.loads(record.read_text())["status"] == status


def test_a_module_its_nearest_tests_kill_outright_is_done(
    workspace: Path, checkout: Path, tmp_path: Path
) -> None:
    (workspace / "tests/test_all.py").write_text("def test_slow():\n    raise SystemExit(1)\n")
    request = mutation.ModuleRequest(
        "app/m.py", ("tests/test_all.py", "tests/test_m.py"), "[[2,2]]", "[[2,2]]"
    )

    left = mutation.settle_nearest([request], mutation.venv_python(), checkout, tmp_path)

    assert left == []
    record = tmp_path / mutation.report.record_name("app/m.py", "")
    assert json.loads(record.read_text())["status"] == "pass"
