"""mutmut's checks before the mutants rerun only the tests that reach one."""

from __future__ import annotations

from pathlib import Path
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


def test_a_test_that_reaches_no_mutant_runs_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for tree in ("app", "tests", "scripts"):
        (tmp_path / tree).mkdir()
    (tmp_path / "app/__init__.py").write_text("")
    (tmp_path / "app/m.py").write_text("def double(value):\n    return value * 2\n")
    (tmp_path / "tests/test_m.py").write_text(TESTS)
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\nmarkers =\n    composio\n    model_onboarding\n    schemathesis\n"
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "tiny"\n')
    request = mutation.ModuleRequest(
        module="app/m.py", testfiles=("tests/test_m.py",), ranges="[[2,2]]", scope="[[2,2]]"
    )
    mutation.configure_mutmut(request, tmp_path)
    log = tmp_path / "ran.log"
    monkeypatch.setenv("RUN_LOG", str(log))
    monkeypatch.setenv("MUTMUT_MAX_CHILDREN", "1")

    rc, output = mutation.run_mutmut(
        request, mutation.venv_python(), tmp_path, time.monotonic() + 90
    )

    assert rc == 0, output
    ran = [line.split(" ", 1) for line in log.read_text().splitlines()]
    assert [mutant for name, mutant in ran if name == "bystander"] == ["stats"]
    covering = [mutant for name, mutant in ran if name == "covering"]
    assert covering[:3] == ["stats", "", "fail"]
    assert covering[3:]
    assert all("__mutmut_" in mutant for mutant in covering[3:])
