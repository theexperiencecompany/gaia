"""`mise test:remote` — dispatch test-remote.yml on the pushed head and report its verdict (scripts/dev/test_remote.py).

Git runs for real against a throwaway origin and clone; GitHub is scripts/ci/tests/github_fake.py's
local server. Not exercised here: a real Actions run (that is the workflow's own proof).
"""

from __future__ import annotations

from collections.abc import Iterator
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ci" / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from github_fake import FakeGitHub, Reply, Request, serve
import test_remote

BRANCH = "feat/thing"
RUN_URL = "https://github.com/o/r/actions/runs/99"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}
FILE = "apps/api/tests/contracts/test_x.py"


def sh(*cmd: str, cwd: Path) -> str:
    env = {**GIT_ENV, "PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp")}
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True, env=env)
    return proc.stdout.strip()


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Clone onto BRANCH with one commit, pushed."""
    origin, clone = tmp_path / "origin.git", tmp_path / "work"
    sh("git", "init", "--bare", "-b", "master", str(origin), cwd=tmp_path)
    sh("git", "clone", str(origin), str(clone), cwd=tmp_path)
    sh("git", "checkout", "-b", BRANCH, cwd=clone)
    (clone / "a.txt").write_text("a\n")
    sh("git", "add", "a.txt", cwd=clone)
    sh("git", "commit", "-m", "wip", cwd=clone)
    sh("git", "push", "-u", "origin", BRANCH, cwd=clone)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(clone)
    return clone


def verdict_zip(doc: dict[str, Any]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("test-python-test-remote.json", json.dumps(doc))
    return buffer.getvalue()


def serve_run(api: FakeGitHub, *, conclusion: str, verdict: dict[str, Any] | None) -> None:
    """Serve the run a dispatch creates, named for the id the dispatch carried."""

    def runs(req: Request) -> Reply:
        dispatched = next(r for r in api.requests if r.path.endswith("/dispatches"))
        assert isinstance(dispatched.body, dict)
        title = f"test-remote {dispatched.body['inputs']['dispatch_id']}"
        other = {"id": 1, "display_title": "test-remote someone-else", "html_url": "x"}
        mine = {"id": 99, "display_title": title, "html_url": RUN_URL}
        return Reply(body={"workflow_runs": [other, mine]})

    api.on("GET", "/workflows/test-remote.yml/runs", responder=runs)
    api.on(
        "GET",
        "/actions/runs/99$",
        Reply(
            body={"id": 99, "status": "completed", "conclusion": conclusion, "html_url": RUN_URL}
        ),
    )
    artifacts = [{"id": 5, "name": "verdict-test-remote", "expired": False}] if verdict else []
    api.on("GET", "/actions/runs/99/artifacts", Reply(body={"artifacts": artifacts}))
    if verdict:
        api.on("GET", "/artifacts/5/zip", Reply(body=verdict_zip(verdict)))


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, work: Path) -> Iterator[FakeGitHub]:
    with serve() as fake_api:
        fake_api.point_client(monkeypatch)
        fake_api.on("POST", "/dispatches", Reply(status=204))
        monkeypatch.setattr(test_remote, "parse_repo", lambda: ("o", "r"))
        monkeypatch.setattr(test_remote.time, "sleep", lambda _s: None)
        yield fake_api


def test_passing_run_dispatches_the_pushed_head_and_exits_zero(
    api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    serve_run(
        api,
        conclusion="success",
        verdict={
            "lane": "test-python/test-remote",
            "status": "pass",
            "summary": "3 test(s) passed",
            "findings": [],
        },
    )

    assert test_remote.main([FILE]) == 0

    dispatch = next(r for r in api.requests if r.path.endswith("/dispatches"))
    head = sh("git", "rev-parse", "HEAD", cwd=Path.cwd())
    assert dispatch.body["ref"] == BRANCH
    assert dispatch.body["inputs"]["ref"] == head
    assert dispatch.body["inputs"]["files"] == FILE
    out = capsys.readouterr().out
    assert out.startswith("test:remote PASS") and RUN_URL in out


def test_failing_run_prints_the_failing_tests_and_exits_one(
    api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    finding = {
        "file": "apps/api/tests/contracts/test_x.py",
        "line": 12,
        "message": "FAILED test_x::test_it",
        "detail": "assert 1 == 2",
    }
    serve_run(
        api,
        conclusion="failure",
        verdict={
            "lane": "test-python/test-remote",
            "status": "fail",
            "summary": "1 of 3 test(s) did not pass",
            "findings": [finding],
        },
    )

    assert test_remote.main([FILE]) == 1

    out = capsys.readouterr().out
    assert out.startswith("test:remote FAIL")
    assert "apps/api/tests/contracts/test_x.py:12 FAILED test_x::test_it" in out
    assert "assert 1 == 2" in out


def test_a_run_that_uploaded_no_verdict_is_a_failure_not_a_pass(
    api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    serve_run(api, conclusion="cancelled", verdict=None)

    assert test_remote.main([FILE]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_unpushed_commits_are_refused_before_anything_is_dispatched(
    api: FakeGitHub, work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (work / "b.txt").write_text("b\n")
    sh("git", "add", "b.txt", cwd=work)
    sh("git", "commit", "-m", "local only", cwd=work)

    assert test_remote.main([FILE]) == 2

    assert "1 unpushed commit" in capsys.readouterr().err
    assert not [r for r in api.requests if r.method == "POST"]


def test_a_branch_with_no_upstream_is_refused(
    api: FakeGitHub, work: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sh("git", "checkout", "-b", "local-only", cwd=work)

    assert test_remote.main([FILE]) == 2

    assert "no upstream" in capsys.readouterr().err
    assert not api.requests


def test_no_files_is_a_usage_error(api: FakeGitHub) -> None:
    assert test_remote.main([]) == 2
    assert not api.requests
