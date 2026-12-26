"""forks.py runs a suite as xdist would: same outcomes, one environment per worker, nothing lost."""

from pathlib import Path
import re
import subprocess
import sys

import pytest

API_ROOT = Path(__file__).resolve().parents[2]
PLUGINS = ("tests._harness.forks", "timeout", "pytest_rerunfailures", "xdist", "pytest_cov")


def _pytest(suite: Path, *args: str) -> subprocess.CompletedProcess[str]:
    loaded = [flag for plugin in PLUGINS for flag in ("-p", plugin)]
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *loaded, "--forks", "3", *args, str(suite)],
        cwd=suite.parent,
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(API_ROOT),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTEST_DEBUG_TEMPROOT": str(suite.parent),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _suite(tmp_path: Path, body: str) -> Path:
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_it.py").write_text(body)
    return suite


@pytest.mark.unit
def test_every_outcome_reaches_the_summary_and_the_junit_file(tmp_path: Path) -> None:
    suite = _suite(
        tmp_path,
        """
import pytest

@pytest.mark.parametrize("n", range(40))
def test_passes(n):
    print("said by", n)

def test_fails():
    print("only my output")
    assert 1 == 2

def test_skips():
    pytest.skip("why")

@pytest.fixture
def broken():
    raise RuntimeError("no fixture")

def test_errors(broken):
    pass
""",
    )
    junit = tmp_path / "junit.xml"

    done = _pytest(suite, f"--junitxml={junit}")

    assert done.returncode == 1, done.stdout + done.stderr
    for count in ("1 failed", "40 passed", "1 skipped", "1 error"):
        assert count in done.stdout.splitlines()[-1], done.stdout
    assert "assert 1 == 2" in done.stdout
    captured = done.stdout.split("Captured stdout call")[1].split("\n")[1]
    assert captured == "only my output"
    assert (
        len(set(re.findall(r'<testcase classname="[^"]*" name="([^"]+)"', junit.read_text()))) == 43
    )


@pytest.mark.unit
def test_a_test_that_passes_on_its_rerun_is_reported_as_flaky(tmp_path: Path) -> None:
    suite = _suite(
        tmp_path,
        """
import pathlib
MARK = pathlib.Path(__file__).with_suffix(".ran")

def test_flaky():
    first = not MARK.exists()
    MARK.touch()
    assert not first

def test_other():
    pass
""",
    )

    done = _pytest(suite, "--reruns", "1", "-rR")

    assert done.returncode == 0, done.stdout + done.stderr
    assert "2 passed" in done.stdout.splitlines()[-1]
    assert "1 rerun" in done.stdout.splitlines()[-1]
    assert "RERUN suite/test_it.py::test_flaky" in done.stdout


@pytest.mark.unit
def test_workers_share_what_was_loaded_and_nothing_a_test_makes(tmp_path: Path) -> None:
    suite = _suite(
        tmp_path,
        """
import os, pathlib, time
import pytest

LOADED_BY = os.getpid()
LOG = pathlib.Path(__file__).parent / "log"

@pytest.fixture(scope="session")
def mine(worker_id, tmp_path_factory):
    return os.getpid()

@pytest.mark.parametrize("n", range(30))
def test_it(n, mine, worker_id, tmp_path):
    time.sleep(0.01)
    assert mine == os.getpid() != LOADED_BY
    assert os.environ["PYTEST_XDIST_WORKER"] == worker_id
    with LOG.open("a") as log:
        log.write(f"{worker_id} {os.getpid()} {LOADED_BY} {tmp_path.parent}\\n")
""",
    )

    done = _pytest(suite)

    assert done.returncode == 0, done.stdout + done.stderr
    rows = [line.split() for line in (suite / "log").read_text().splitlines()]
    assert len(rows) == 30
    assert {row[0] for row in rows} == {"gw0", "gw1", "gw2"}
    # One load, three workers, and a directory and a process to each.
    assert len({row[2] for row in rows}) == 1
    assert len({(row[0], row[1], row[3]) for row in rows}) == 3


@pytest.mark.unit
def test_a_worker_that_dies_fails_the_run_and_names_the_test(tmp_path: Path) -> None:
    suite = _suite(
        tmp_path,
        """
import os

def test_kills_its_worker():
    os._exit(3)

def test_a():
    pass

def test_b():
    pass
""",
    )

    done = _pytest(suite)

    assert done.returncode == 1, done.stdout + done.stderr
    assert "exited 3 running suite/test_it.py::test_kills_its_worker" in done.stdout
    assert "test(s) never ran" in done.stdout


@pytest.mark.unit
def test_a_hung_test_times_out_and_the_rest_still_run(tmp_path: Path) -> None:
    suite = _suite(
        tmp_path,
        """
import time

def test_hangs():
    time.sleep(30)

def test_a():
    pass

def test_b():
    pass
""",
    )

    done = _pytest(suite, "--timeout=1")

    assert done.returncode == 1, done.stdout + done.stderr
    assert "1 failed, 2 passed" in done.stdout.splitlines()[-1]
    assert "Timeout" in done.stdout


HANGS_IN_TEARDOWN = """
import time
import pytest

@pytest.fixture
def never_ends():
    yield
    while True:
        time.sleep(1)

def test_hangs(never_ends):
    time.sleep(30)
"""
HANGS_ON_ITS_RERUN = """
import time

def test_hangs():
    while True:
        time.sleep(1)
"""


@pytest.mark.unit
@pytest.mark.parametrize(
    "hangs", [HANGS_IN_TEARDOWN, HANGS_ON_ITS_RERUN], ids=["teardown", "rerun"]
)
def test_a_hang_past_its_timeout_ends_the_run_and_names_the_test(
    tmp_path: Path, hangs: str
) -> None:
    suite = _suite(tmp_path, f"{hangs}\ndef test_a():\n    pass\n\ndef test_b():\n    pass\n")

    done = _pytest(suite, "--timeout=1", "--reruns=1")

    assert done.returncode == 1, done.stdout + done.stderr
    assert "exited -6 running suite/test_it.py::test_hangs" in done.stdout
    assert 'test_it.py", line' in done.stderr


MEASURES_ITS_OWN = """
    import coverage
    own = coverage.Coverage(data_file=None)
    own.start()
    own.stop()
"""


@pytest.mark.unit
@pytest.mark.parametrize(
    ("before", "context"),
    [("", ()), ("", ("--cov-context=test",)), (MEASURES_ITS_OWN, ())],
    ids=["plain", "contexts", "a test measures its own"],
)
def test_coverage_counts_what_every_worker_ran(
    tmp_path: Path, before: str, context: tuple[str, ...]
) -> None:
    lines = "\n".join(f"def f{n}():\n    return {n}" for n in range(12))
    suite = _suite(
        tmp_path,
        f"""
import pytest
import measured

@pytest.mark.parametrize("n", range(12))
def test_it(n):{before}
    assert getattr(measured, f"f{{n}}")() == n
""",
    )
    (suite / "measured.py").write_text(lines + "\ndef never():\n    return 1\n")

    done = _pytest(suite, "--cov=measured", "--cov-report=term-missing", *context)

    assert done.returncode == 0, done.stdout + done.stderr
    # 26 lines, and only the body of the function no test calls is missing.
    assert re.search(r"measured\.py\s+26\s+1\s+96%\s+26", done.stdout), done.stdout
