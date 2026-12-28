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


def _statuses(workspace: Path) -> dict[str, str]:
    results = mutation.read_results(mutation.venv_python(), workspace)
    assert not isinstance(results, mutation.Outcome)
    return dict(results)


def _mutate(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, *requests: mutation.ModuleRequest
) -> str:
    mutation.configure_mutmut(requests, workspace)
    monkeypatch.setenv("MUTMUT_MAX_CHILDREN", "1")
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    _rc, output = mutation.run_mutmut(
        requests, mutation.venv_python(), workspace, time.monotonic() + 90
    )
    return output


def test_a_mutant_whose_tests_could_not_run_is_not_called_killed(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pytest's usage error escaped the child, whose exit code 1 mutmut reads as a failing test."""
    (workspace / "tests/test_m.py").write_text(
        "import os\nimport pytest\nfrom app.m import double\n\n"
        "if '__mutmut_' in os.environ.get('MUTANT_UNDER_TEST', ''):\n"
        "    raise pytest.UsageError('no such test')\n\n\n"
        "def test_it():\n    assert double(3) == 6\n"
    )
    (workspace / "tests/conftest.py").write_text(
        "import os\nimport pytest\n\n\n"
        "def pytest_configure():\n"
        "    if '__mutmut_' in os.environ.get('MUTANT_UNDER_TEST', ''):\n"
        "        raise pytest.UsageError('no such test')\n"
    )

    output = _mutate(workspace, monkeypatch, _request("m"))

    assert set(_statuses(workspace).values()) == {"suspicious"}, output


def test_the_tests_of_a_module_with_no_mutant_are_not_run(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two of eight database modules had no mutant, and a third of the batch's tests were theirs."""
    monkeypatch.setenv("RUN_LOG", str(workspace / "ran.log"))
    (workspace / "app/n.py").write_text("LIMIT = 3\nNAME = LIMIT\n")
    (workspace / "tests/test_n.py").write_text("def test_unrelated():\n    assert True\n")

    output = _mutate(workspace, monkeypatch, _request("m"), _request("n"))

    assert "test_reaches_the_function" in output
    assert "test_unrelated" not in output
    assert set(_statuses(workspace).values()) == {"killed"}


def test_the_longest_mutant_starts_first(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (workspace / "app/m.py").write_text(
        "def quick(value):\n    return value * 2\n\n\ndef slow(value):\n    return value * 3\n"
    )
    (workspace / "tests/test_m.py").write_text(
        "import os\nimport time\nfrom app.m import quick, slow\n\n\n"
        "def _ran(name):\n"
        "    with open(os.environ['RUN_LOG'], 'a') as log:\n"
        "        log.write(f\"{name} {os.environ['MUTANT_UNDER_TEST']}\\n\")\n\n\n"
        "def test_quick():\n    _ran('quick')\n    assert quick(1) == 2\n\n\n"
        "def test_slow():\n    _ran('slow')\n    time.sleep(0.3)\n    assert slow(1) == 3\n"
    )
    log = workspace / "ran.log"
    monkeypatch.setenv("RUN_LOG", str(log))
    request = mutation.ModuleRequest("app/m.py", ("tests/test_m.py",), "[[1,6]]", "[[1,6]]")

    output = _mutate(workspace, monkeypatch, request)

    order = [line.split()[0] for line in log.read_text().splitlines() if "__mutmut_" in line]
    assert order == sorted(order, reverse=True), output
    assert set(order) == {"quick", "slow"}


def test_a_mutant_that_breaks_the_test_setup_is_killed(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same tests run without the mutant, so it is the mutant that stopped them."""
    monkeypatch.setenv("RUN_LOG", str(workspace / "ran.log"))
    (workspace / "tests/conftest.py").write_text(
        "import pytest\nfrom app.m import double\n\n\n"
        "def pytest_configure():\n"
        "    if double(3) != 6:\n        raise pytest.UsageError('no setup')\n"
    )

    output = _mutate(workspace, monkeypatch, _request("m"))

    assert set(_statuses(workspace).values()) == {"killed"}, output
