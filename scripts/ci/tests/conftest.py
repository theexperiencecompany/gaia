"""Every harness test runs against a verdict dir of its own.

The scripts under test are the real lane scripts, and they reach for the job's
shared state through the environment: `verdict.py emit` resolves
`$GAIA_VERDICT_DIR > $RUNNER_TEMP/verdicts`, and a runner always sets
RUNNER_TEMP. A sandboxed shard that inherits it writes a verdict for a lane the
harness job does not own into the job's real upload directory, and the
ownership check fails the job (run 34595547568). A private verdict dir is the
top rung so the real resolution still runs; tests that prove the lower rungs
strip it themselves.

Every other variable the lane scripts read from their job is cleared, so each test
states its own inputs: the harness itself runs inside a CI job and under xdist, and
a sandboxed slice that inherited PYTEST_XDIST_WORKER ran its serial retry as a
worker (run 2165's harness-tests).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import shutil
import sys

# The scripts import `lib.*` from their own directory; tests import them the same way.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from github_fake import FakeGitHub, serve
import pytest

# What the job running the harness exports, and the scripts under test read.
INHERITED_JOB_ENV = (
    "SLICE_NAME",
    "SLICE_PATHS",
    "SLICE_IGNORE",
    "BASE_REF",
    "MAP_DIR",
    "TEST_IMPACT_ENABLED",
    "CI_TIER",
    "COVERAGE",
    "FLAKE_GATE_SELECTION",
    "GITHUB_OUTPUT",
    "GITHUB_STEP_SUMMARY",
    "GITHUB_REPOSITORY",
    "GITHUB_HEAD_REF",
    "GITHUB_EVENT_NAME",
    # ci.yml sets these for every step; a test that sets GITHUB_EVENT_NAME means it.
    "CI_EVENT",
    "QUEUE_BASE_REF",
    "QUEUE_BASE_SHA",
    "PR_LABELS",
    "GITHUB_RUN_ID",
    "GITHUB_SHA",
    "RUNNER_TEMP",
    "PYTEST_XDIST_WORKER",
    "PYTEST_XDIST_WORKER_COUNT",
    "PYTEST_XDIST_TESTRUNUID",
)


@pytest.fixture(autouse=True)
def _private_job_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in INHERITED_JOB_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GAIA_VERDICT_DIR", str(tmp_path / "verdicts"))
    # Off Linux there is no tmpfs, and mutation.py would stage inside apps/api,
    # under the tree other tests are walking.
    monkeypatch.setenv("MUTMUT_WORKDIR_BASE", str(tmp_path / "mutation-work"))


@pytest.fixture
def github() -> Iterator[FakeGitHub]:
    """Serve a local api.github.com that runner.py reaches over real HTTP (see github_fake.py)."""
    with serve() as fake:
        yield fake


@pytest.fixture
def api(github: FakeGitHub, monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    """Point an in-process lib/github.py client at the fake GitHub, never at a real token."""
    github.point_client(monkeypatch)
    return github


@pytest.fixture
def flock() -> str:
    """Skip unless flock exists — absent on stock macOS, where acquire fails open before the pool."""
    path = shutil.which("flock")
    if path is None:
        pytest.skip("flock absent (governor is Linux-box-only)")
    return path
