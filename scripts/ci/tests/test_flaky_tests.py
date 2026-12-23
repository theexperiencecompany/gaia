"""Flaky-test tracking: one `flaky: <node id>` issue per test that passed only on its rerun.

The queue and master let such a test through with a warning, which nobody read.
The issue is the record; these tests pin that it is created once, counted per
run, reopened when closed, and never able to fail the job.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from github_fake import FakeGitHub, Reply, Request
from lib import output_findings
import pytest
import verdict

REPO = "theexperiencecompany/gaia"
RUN_URL = f"https://github.com/{REPO}/actions/runs/7"
OTHER_RUN_URL = f"https://github.com/{REPO}/actions/runs/8"
ISSUES = rf"/repos/{REPO}/issues$"
NODE = "tests/unit/test_x.py::test_flaky[a[b]]"
TRACEBACK = "    assert x\nE   AssertionError: first run"

RERUN_OUTPUT = f"""\
R.R.F                                                                    [100%]
=========================== rerun test summary info ============================
RERUN {NODE}
{TRACEBACK}
PASSED {NODE}
RERUN tests/unit/test_y.py::test_broken
E   AssertionError: broken
=========================== short test summary info ============================
FAILED tests/unit/test_y.py::test_broken - AssertionError: broken
1 failed, 1 passed, 2 rerun in 0.89s
"""


def _report(tmp_path: Path, *nodes: str) -> str:
    path = tmp_path / "flaky.json"
    path.write_text(json.dumps([{"nodeid": n, "traceback": TRACEBACK} for n in nodes]))
    return str(path)


def _track(report: str, run_url: str = RUN_URL) -> int:
    return verdict.cmd_flaky_issues([report, "--repo", REPO, "--run-url", run_url])


def _issue(body: str, *, state: str = "open", number: int = 12) -> dict[str, Any]:
    return {"number": number, "title": f"flaky: {NODE}", "state": state, "body": body}


def _writes(api: FakeGitHub) -> list[Request]:
    return [r for r in api.requests if r.method in {"POST", "PATCH"}]


def _body(request: Request) -> dict[str, Any]:
    assert isinstance(request.body, dict)
    return cast("dict[str, Any]", request.body)


def test_only_a_test_that_passed_on_its_rerun_is_flaky() -> None:
    found = output_findings.flaky_tests(RERUN_OUTPUT)

    assert found == [{"nodeid": NODE, "traceback": TRACEBACK}]


def test_output_without_a_rerun_summary_has_no_flaky_test() -> None:
    assert output_findings.flaky_tests("2 passed in 0.1s\n") == []


def test_a_new_flaky_test_opens_one_labelled_issue(api: FakeGitHub, tmp_path: Path) -> None:
    api.on("GET", ISSUES, Reply(body=[]))
    api.on("POST", ISSUES, Reply(201, {"number": 1}))

    assert _track(_report(tmp_path, NODE)) == 0

    (created,) = _writes(api)
    body = _body(created)
    assert body["title"] == f"flaky: {NODE}"
    assert body["labels"] == ["flaky-test"]
    assert f"Last seen: {RUN_URL}" in body["body"]
    assert "Occurrences: 1" in body["body"]
    assert "AssertionError: first run" in body["body"]


def test_a_known_flaky_test_updates_its_issue_instead_of_opening_another(
    api: FakeGitHub, tmp_path: Path
) -> None:
    previous = f"- Last seen: {OTHER_RUN_URL}\n- Occurrences: 3\n"
    api.on("GET", ISSUES, Reply(body=[_issue(previous)]))
    api.on("PATCH", ISSUES.replace("issues$", "issues/12$"), Reply(body={}))

    assert _track(_report(tmp_path, NODE)) == 0

    (patched,) = _writes(api)
    assert patched.method == "PATCH"
    body = _body(patched)
    assert "Occurrences: 4" in body["body"]
    assert f"Last seen: {RUN_URL}" in body["body"]


def test_a_closed_issue_is_reopened(api: FakeGitHub, tmp_path: Path) -> None:
    previous = f"- Last seen: {OTHER_RUN_URL}\n- Occurrences: 1\n"
    api.on("GET", ISSUES, Reply(body=[_issue(previous, state="closed")]))
    api.on("PATCH", ISSUES.replace("issues$", "issues/12$"), Reply(body={}))

    assert _track(_report(tmp_path, NODE)) == 0

    (patched,) = _writes(api)
    assert _body(patched)["state"] == "open"


def test_a_rerun_of_the_same_run_does_not_count_twice(api: FakeGitHub, tmp_path: Path) -> None:
    previous = f"- Last seen: {RUN_URL}\n- Occurrences: 2\n"
    api.on("GET", ISSUES, Reply(body=[_issue(previous)]))
    api.on("PATCH", ISSUES.replace("issues$", "issues/12$"), Reply(body={}))

    assert _track(_report(tmp_path, NODE)) == 0

    (patched,) = _writes(api)
    assert "Occurrences: 2" in _body(patched)["body"]


def test_a_github_failure_is_a_warning_never_a_failed_job(
    api: FakeGitHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    api.on("GET", ISSUES, Reply(body=[]))
    api.on("POST", ISSUES, Reply(422, {"message": "Validation Failed"}))

    assert _track(_report(tmp_path, NODE, "tests/unit/test_z.py::test_other")) == 0

    assert capsys.readouterr().out.count("::warning::flaky-issues:") == 2


def test_an_unreadable_issue_listing_is_a_warning_never_a_failed_job(
    api: FakeGitHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    api.on("GET", ISSUES, Reply(503, {"message": "unavailable"}))

    assert _track(_report(tmp_path, NODE)) == 0

    assert "::warning::flaky-issues:" in capsys.readouterr().out
    assert _writes(api) == []


def test_a_slice_that_never_reached_its_flake_gate_has_nothing_to_track(
    api: FakeGitHub, tmp_path: Path
) -> None:
    assert _track(str(tmp_path / "missing.json")) == 0
    assert api.requests == []
