"""`mise ci:remote` — the failure itself, not a link to it (scripts/dev/ci_remote.py).

What this covers is the gap between "the PR is red" and "here is what broke".
The old output printed `FAIL <name> <url>`; following that URL led to
`gh run view --log`, which refuses until the whole run completes, so the working
path was downloading the job's artifact and grepping a 190k-line log — ~12
commands per red lane.

Every assertion here is about that gap closing:
  - a lane's verdict artifact is read (artifacts are downloadable mid-run) and
    rendered as `file:line — message`, with long detail folded behind
    `--verbose`;
  - when a lane uploaded no verdict, the job log is cleaned (ANSI, the per-line
    timestamp prefix, grouping markers) and windowed on the *last* `##[error]`
    rather than the literal end of the file — the fixture is a trimmed excerpt
    of a genuine shard log (PR #1161, run 34530501840, mutation-log-2) where the
    error sits 51 lines from the end, so a plain tail shows `git config` calls;
  - a stack PR whose GitHub base disagrees with its stack parent is called out,
    because that mismatch scoped a gate to 119 modules instead of 11;
  - `--json` carries the same four things so an agent can parse them.

The network seam is HTTP: every read goes through the real lib/github.py client
(retries included) to scripts/ci/tests/github_fake.py's local server, the PR
lookup and the `--rerun-timeouts` write included. Only `gh stack view`, which
reads the local gh-stack extension, still shells out.

Run: uv run pytest scripts/dev/tests/test_ci_remote.py -p no:xdist
"""

from __future__ import annotations

from collections.abc import Iterator
import io
import json
import os
from pathlib import Path
import signal
import sys
from typing import Any
import urllib.parse
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ci" / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ci_remote  # the path insert above must precede this import
from github_fake import FakeGitHub, Reply, Request, serve

# A trimmed excerpt of the real job log for `mutation (shard 3/6 (19 modules))` — the bytes
# `gh api .../jobs/103050508136/logs` returns, ISO prefixes and all. The last
# `##[error]` is followed by post-job cleanup, which is the whole point.
REAL_JOB_LOG = (
    "2026-09-10T21:39:26.6261000Z tests/unit/workers/test_worker_lifecycle.py::test_max_jobs PASSED [ 67%]\n"
    "2026-09-10T21:39:26.6261100Z tests/unit/workers/test_worker_lifecycle.py::test_log_results FAILED [ 68%]\n"
    "2026-09-10T21:39:26.6261409Z ===================== 76 passed in 6.58s =====================\n"
    "2026-09-10T21:39:26.6261514Z     exit code 0\n"
    "2026-09-10T21:39:26.6261522Z \n"
    "2026-09-10T21:39:26.6263167Z SKIP: app/workers/config/worker_settings.py — no covering tests\n"
    "2026-09-10T21:39:26.6263384Z       mutmut 3.7 cannot mutate decorated functions (FastAPI\n"
    "2026-09-10T21:39:26.6267265Z ##[error]mutation failed for: app/api/v1/endpoints/bot.py\n"
    "2026-09-10T21:39:26.6270852Z ##[error]Process completed with exit code 1.\n"
    "2026-09-10T21:39:26.6404318Z ##[group]Run actions/upload-artifact@043fb46\n"
    "2026-09-10T21:39:26.6405100Z   compression-level: 6\n"
    "2026-09-10T21:39:26.6405943Z ##[endgroup]\n"
    "2026-09-10T21:39:27.8128627Z \x1b[36mUploading artifact: mutation-log-2.zip\x1b[0m\n"
    "2026-09-10T21:39:33.6318578Z [command]/usr/bin/git config --global --add safe.directory /x\n"
    "2026-09-10T21:39:33.9560775Z Cleaning up orphan processes\n"
)

VERDICT: dict[str, Any] = {
    "lane": "mutation-shard-3",
    "status": "fail",
    "summary": "2 modules have surviving mutants",
    "findings": [
        {
            "file": "app/api/v1/endpoints/bot.py",
            "line": 212,
            "message": "survivor: the once-a-day claim always succeeds",
            "detail": "line 1\nline 2\nline 3\nline 4\nline 5",
        },
        {"file": "app/services/payments/payment_webhook_service.py", "message": "survivor: no-op"},
    ],
    "advice": ["Reproduce with `mise mutation:replay app/api/v1/endpoints/bot.py`."],
}

PR_META: dict[str, Any] = {
    "number": 7,
    "title": "feat: a thing",
    "url": "https://github.com/o/r/pull/7",
    "headRefOid": "abc123",
    "state": "OPEN",
    "isCrossRepository": False,
    "baseRefName": "master",
    "headRefName": "feat/thing",
    "isDraft": False,
    "mergeable": "MERGEABLE",
    "reviewDecision": None,
    "reviewThreads": {"totalCount": 1, "nodes": [{"isResolved": True}]},
}
OPEN_PR_NODE: dict[str, Any] = {
    "number": 7,
    "url": "https://github.com/o/r/pull/7",
    "headRefOid": "abc123",
    "state": "OPEN",
    "isCrossRepository": False,
    "headRepositoryOwner": {"login": "o"},
}

FAILED_CHECK: dict[str, Any] = {
    "name": "mutation (shard 3/6 (19 modules))",
    "status": "completed",
    "conclusion": "failure",
    "html_url": "https://github.com/o/r/actions/runs/99/job/1234",
    "app": {"slug": "github-actions"},
}
PASSED_CHECK: dict[str, Any] = {
    "name": "lint-node",
    "status": "completed",
    "conclusion": "success",
    "html_url": "https://github.com/o/r/actions/runs/99/job/1235",
    "app": {"slug": "github-actions"},
}

# The two checks master's ruleset requires, both green: what a finished run has.
REQUIRED_GREEN: list[dict[str, Any]] = [
    dict(
        PASSED_CHECK,
        name="quality-gate",
        html_url="https://github.com/o/r/actions/runs/99/job/1299",
    ),
    dict(
        PASSED_CHECK,
        name="Validate PR Title",
        html_url="https://github.com/o/r/actions/runs/55/job/5500",
    ),
]


# The master ruleset's required checks, as `rules/branches/master` returns them.
MASTER_RULES: list[dict[str, Any]] = [
    {"type": "merge_queue", "parameters": {}},
    {
        "type": "required_status_checks",
        "parameters": {
            "required_status_checks": [
                {"context": "Validate PR Title", "integration_id": 15368},
                {"context": "quality-gate", "integration_id": 15368},
            ]
        },
    },
]
# Run 99 is ci.yml, the workflow whose quality-gate job is required.


def workflow_run(run_id: int, workflow_id: int, name: str, path: str) -> dict[str, Any]:
    return {
        "id": run_id,
        "workflow_id": workflow_id,
        "name": name,
        "path": f".github/workflows/{path}",
        "status": "completed",
        "conclusion": "success",
        "html_url": f"https://github.com/o/r/actions/runs/{run_id}",
    }


CI_RUN = workflow_run(99, 394732533, "CI", "ci.yml")
REACT_DOCTOR_RUN = workflow_run(77, 2, "React Doctor", "react-doctor.yml")
PR_TITLE_RUN = workflow_run(55, 3, "PR Title", "pr-title.yml")
REACT_DOCTOR_RED: dict[str, Any] = {
    "name": "react-doctor",
    "status": "completed",
    "conclusion": "failure",
    "html_url": "https://github.com/o/r/actions/runs/77/job/7701",
    "app": {"slug": "github-actions"},
}
SONAR_RED: dict[str, Any] = {
    "name": "SonarCloud Code Analysis",
    "status": "completed",
    "conclusion": "failure",
    "html_url": "https://sonarcloud.io/dashboard?id=x",
    "app": {"slug": "sonarqubecloud"},
}


def verdict_zip(*verdicts: dict[str, Any]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for i, verdict in enumerate(verdicts):
            archive.writestr(f"verify-logs/verdicts/{i}.json", json.dumps(verdict))
    return buffer.getvalue()


class FakeGh:
    """Answers GitHub API requests with canned payloads and records the paths asked for."""

    def __init__(
        self,
        *,
        checks: list[dict[str, Any]],
        pr_meta: dict[str, Any] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        zip_blobs: dict[int | None, bytes] | None = None,
        job_log: str = REAL_JOB_LOG,
    ) -> None:
        self.checks = checks
        # The legacy commit-status endpoint; only the tests that read it set it.
        self.statuses: list[dict[str, Any]] = []
        self.pr_meta = pr_meta or PR_META
        self.artifacts = artifacts if artifacts is not None else []
        # Keyed by artifact id; the None key is served for any artifact id.
        self.zip_blobs = zip_blobs or {}
        self.job_log = job_log
        # Every PR ever opened from the branch, newest first, as the lookup serves them.
        self.branch_prs = [OPEN_PR_NODE]
        # Branch name -> head sha on origin; read only when a branch has no PR.
        self.branch_heads = {"master": "f00dbabe", "feat/thing": "abc123"}
        self.calls: list[str] = []
        self.rules: dict[str, list[dict[str, Any]]] = {"master": MASTER_RULES}
        # The head's Actions runs: CI by default; the superseded-run and merge-gate tests set others.
        self.workflow_runs: list[dict[str, Any]] = [CI_RUN]

    def respond(self, req: Request) -> Reply:
        path = req.path
        self.calls.append(path)
        if path == "/graphql":
            return self.graphql(req)
        if req.method == "POST" and path.endswith("/rerun-failed-jobs"):
            return Reply(201)
        return self.repo_read(path) or self.run_read(path)

    def graphql(self, req: Request) -> Reply:
        query = req.body.get("query", "") if isinstance(req.body, dict) else ""
        if "pullRequests(headRefName" in query:
            repository = {"pullRequests": {"nodes": self.branch_prs}}
        else:
            repository = {"pullRequest": self.pr_meta}
        return Reply(body={"data": {"repository": repository}})

    def repo_read(self, path: str) -> Reply | None:
        """Answer reads of the repository itself: its rulesets, default branch and branch heads."""
        if "/rules/branches/" in path:
            return Reply(body=self.rules.get(path.split("/rules/branches/", 1)[1], []))
        if path == "/repos/o/r":
            return Reply(body={"default_branch": "master"})
        if not path.startswith("/repos/o/r/branches/"):
            return None
        branch = urllib.parse.unquote(path.removeprefix("/repos/o/r/branches/"))
        if branch not in self.branch_heads:
            return Reply(404, {"message": "Branch not found"})
        return Reply(body={"name": branch, "commit": {"sha": self.branch_heads[branch]}})

    def run_read(self, path: str) -> Reply:
        """Answer reads of a head: its runs, checks and statuses, and what its jobs uploaded."""
        listings = {
            "/check-runs": ("check_runs", self.checks),
            "/status": ("statuses", self.statuses),
            "/actions/runs": ("workflow_runs", self.workflow_runs),
            "/artifacts": ("artifacts", self.artifacts),
        }
        for suffix, (key, items) in listings.items():
            if path.endswith(suffix):
                return Reply(body={key: items})
        if path.endswith("/zip"):
            artifact_id = int(path.rsplit("/", 2)[-2])
            return Reply(body=self.zip_blobs.get(artifact_id, self.zip_blobs.get(None, b"")))
        if path.endswith("/logs"):
            return Reply(body=self.job_log.encode())
        return Reply(418, {"message": f"unexpected request {path}"})


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGitHub]:
    """Serve a local GitHub that the real lib/github.py client talks to."""
    with serve() as fake_api:
        fake_api.point_client(monkeypatch)
        yield fake_api


@pytest.fixture
def wire(api: FakeGitHub, monkeypatch: pytest.MonkeyPatch):
    """Serve a FakeGh's payloads over HTTP and stub the git / gh-stack lookups around it."""

    def install(fake: FakeGh, stack: dict[str, Any] | None = None) -> FakeGh:
        # Looked up per request, so a test can swap fake.respond after wiring.
        for method in ("GET", "POST"):
            api.on(method, ".*", responder=lambda req: fake.respond(req))
        monkeypatch.setattr(ci_remote, "parse_repo", lambda: ("o", "r"))
        monkeypatch.setattr(ci_remote, "current_branch", lambda: "feat/thing")
        monkeypatch.setattr(ci_remote, "fetch_stack", lambda _repo: stack)
        # Off the box by default: the real call shells out to runner.py, and a
        # suite whose output depends on the host's load average is not a test.
        monkeypatch.setattr(ci_remote, "runner_health", lambda: None)
        return fake

    return install


def run_cli(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["ci_remote.py", *argv])
    return ci_remote.main()


# --------------------------------------------------------------------- log tail cleaning


def test_the_tail_is_cleaned_of_everything_that_makes_a_raw_log_unreadable() -> None:
    lines = ci_remote.clean_log(REAL_JOB_LOG)
    joined = "\n".join(lines)
    assert "2026-09-10T21:39" not in joined, "per-line ISO timestamp prefix survived"
    assert "\x1b[" not in joined, "ANSI escapes survived"
    assert "##[group]" not in joined and "##[endgroup]" not in joined
    assert "" not in lines, "blank lines survived"
    assert "ERROR: Process completed with exit code 1." in lines
    # A -vv shard prints hundreds of PASSED lines; they would fill the window.
    assert not any("PASSED [" in line for line in lines)
    assert any("test_log_results FAILED [ 68%]" in line for line in lines)


def test_the_run_view_prefix_form_is_stripped_too() -> None:
    raw = "shard 3\tRun mutation\t2026-09-10T21:39:26.6267265Z ##[error]mutation failed for: x.py"
    assert ci_remote.clean_log(raw) == ["ERROR: mutation failed for: x.py"]


def test_the_tail_ends_at_the_failure_not_at_the_end_of_the_log() -> None:
    """A shard log's literal tail is artifact uploads and `git config` calls."""
    tail = ci_remote.failure_tail(ci_remote.clean_log(REAL_JOB_LOG), limit=5)
    assert tail[-1] == "ERROR: Process completed with exit code 1."
    assert "mutation failed for: app/api/v1/endpoints/bot.py" in tail[-2]
    assert not any("Cleaning up orphan processes" in line for line in tail)
    assert not any("git config" in line for line in tail)
    assert len(tail) == 5


def test_a_log_with_no_error_marker_falls_back_to_the_literal_tail() -> None:
    lines = [f"line {i}" for i in range(10)]
    assert ci_remote.failure_tail(lines, limit=3) == ["line 7", "line 8", "line 9"]


# ------------------------------------------------------------------------ verdict output


def test_a_failing_verdict_prints_lane_summary_and_file_line_message(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(
        FakeGh(
            checks=[FAILED_CHECK, PASSED_CHECK],
            artifacts=[{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}],
            zip_blobs={None: verdict_zip(VERDICT)},
        )
    )
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "FAIL  mutation (shard 3/6 (19 modules))  [failed]" in out
    assert "  mutation-shard-3  [fail]" in out
    assert "2 modules have surviving mutants" in out
    assert "app/api/v1/endpoints/bot.py:212 — survivor: the once-a-day claim always succeeds" in out
    # A finding with no line number still renders, without a dangling colon.
    assert "app/services/payments/payment_webhook_service.py — survivor: no-op" in out


def test_long_detail_is_folded_to_three_lines_until_verbose(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    args: dict[str, Any] = {
        "checks": [FAILED_CHECK],
        "artifacts": [{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}],
        "zip_blobs": {None: verdict_zip(VERDICT)},
    }
    wire(FakeGh(**args))
    run_cli(monkeypatch, [])
    folded = capsys.readouterr().out
    assert "line 3" in folded and "line 4" not in folded
    assert "… 2 more lines (--verbose)" in folded

    wire(FakeGh(**args))
    run_cli(monkeypatch, ["--verbose"])
    full = capsys.readouterr().out
    assert "line 5" in full
    assert "more lines (--verbose)" not in full


def test_the_verdict_is_preferred_and_the_job_log_is_not_fetched(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(
        FakeGh(
            checks=[FAILED_CHECK],
            artifacts=[{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}],
            zip_blobs={None: verdict_zip(VERDICT)},
        )
    )
    run_cli(monkeypatch, ["--verbose"])
    assert not any(c.endswith("/logs") for c in fake.calls), "job log fetched despite a verdict"
    assert "verdict artifact" in capsys.readouterr().out


class ReplacedVerdict(FakeGh):
    """The lane re-uploads its verdict between the listing and the download, so the listed id is gone."""

    def respond(self, req: Request) -> Reply:
        if req.path.endswith("/artifacts/55/zip"):
            self.calls.append(req.path)
            return Reply(404, {"message": "Not Found"})
        out = super().respond(req)
        if req.path.endswith("/artifacts"):
            self.artifacts = [{"id": 56, "name": "verdict-mutation-shard-3", "expired": False}]
        return out


def test_a_verdict_artifact_replaced_while_it_is_read_is_read_from_its_replacement(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(ReplacedVerdict(checks=[FAILED_CHECK], zip_blobs={56: verdict_zip(VERDICT)}))
    fake.artifacts = [{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}]

    run_cli(monkeypatch, ["--verbose"])

    assert "verdict artifact" in capsys.readouterr().out
    assert any(call.endswith("/artifacts/56/zip") for call in fake.calls)


class RunWithNoArtifactListYet(FakeGh):
    """GitHub answers 404 for the artifact list of a run it has only just created."""

    def respond(self, req: Request) -> Reply:
        if req.path.endswith("/artifacts"):
            return Reply(404, {"message": "Not Found"})
        return super().respond(req)


def test_a_run_with_no_artifact_list_yet_reads_as_a_lane_without_a_verdict(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: ci:watch died on a 404 from the artifact list of a run created seconds earlier."""
    wire(RunWithNoArtifactListYet(checks=[FAILED_CHECK]))

    assert run_cli(monkeypatch, []) == 1
    assert "lane uploaded no verdict artifact — log tail" in capsys.readouterr().out


def test_a_lane_with_no_verdict_falls_back_to_the_job_log_and_says_so(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(FakeGh(checks=[FAILED_CHECK], artifacts=[]))
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "lane uploaded no verdict artifact — log tail" in out
    assert "ERROR: mutation failed for: app/api/v1/endpoints/bot.py" in out
    assert "actions/jobs/1234/logs" in " ".join(fake.calls)


def test_an_external_check_says_to_open_the_url_rather_than_inventing_a_source(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    external = dict(
        FAILED_CHECK,
        name="SonarCloud",
        html_url="https://github.com/o/r/runs/9",
        app={"slug": "sonarcloud"},
    )
    wire(FakeGh(checks=[external]))
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "external check (sonarcloud) — open the URL" in out
    assert "https://github.com/o/r/runs/9" in out


def test_a_matrix_jobs_artifact_name_still_matches_its_check() -> None:
    verdict: ci_remote.Verdict = {"lane": "test-python", "artifact": "verdict-test-python-unit-a"}
    assert ci_remote.verdict_matches(verdict, "test-python (unit-a)")
    assert not ci_remote.verdict_matches(verdict, "test-typescript")


def test_a_failing_verdict_whose_lane_matches_no_check_is_still_printed(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    orphan = dict(VERDICT, lane="dead-code", summary="3 unused exports")
    wire(
        FakeGh(
            checks=[FAILED_CHECK],
            artifacts=[{"id": 55, "name": "verdict-dead-code", "expired": False}],
            zip_blobs={None: verdict_zip(orphan)},
        )
    )
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "a lane failed inside a passing job" in out
    assert "3 unused exports" in out


# ---------------------------------------------------------------------------- PR lookup


def graphql_variables(api: FakeGitHub, marker: str) -> list[Any]:
    """List the variables of every GraphQL request whose query contains marker."""
    return [
        r.body["variables"]
        for r in api.requests
        if r.path == "/graphql" and isinstance(r.body, dict) and marker in r.body["query"]
    ]


def test_a_branch_with_no_pr_is_read_at_its_head_commit(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGh(checks=[PASSED_CHECK])
    fake.branch_prs = []
    wire(fake)
    assert run_cli(monkeypatch, []) == 0
    assert "/repos/o/r/commits/abc123/check-runs" in fake.calls
    assert "Branch feat/thing @ abc123 (no PR)" in capsys.readouterr().out


def test_a_branch_with_no_pr_and_none_on_origin_fails_loud(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGh(checks=[PASSED_CHECK])
    fake.branch_prs = []
    fake.branch_heads = {}
    wire(fake)
    assert run_cli(monkeypatch, ["--json", "--compact", "--no-stack"]) == 2
    out = capsys.readouterr().out
    assert "no PR and no branch 'feat/thing' on o/r" in json.loads(out)["error"]


def test_ci_watch_master_waits_for_the_gate_its_push_run_creates(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: ci:watch could not watch master, so an agent hand-wrote an API poller."""
    fake = SequencedGh(
        [[PENDING_CHECK], [PASSED_CHECK], [PASSED_CHECK, REQUIRED_GREEN[0]]],
        run_polls=[[ci_run(99, "in_progress")], [CI_RUN], [CI_RUN]],
    )
    fake.branch_prs = []
    wire(fake)
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack", "master"]) == 0
    # Validate PR Title never runs on a push, so master's watch does not wait for it.
    assert fake.check_polls == 3, "settled before quality-gate reported"
    assert "/repos/o/r/commits/f00dbabe/check-runs" in fake.calls


def test_ci_watch_master_stops_at_a_red_lane_of_its_push_run(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = SequencedGh([[PENDING_CHECK], [FAILED_CHECK, PENDING_CHECK]], job_log="")
    fake.branch_prs = []
    wire(fake)
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack", "master"]) == 1
    assert fake.check_polls == 2


def test_ci_watch_master_waits_through_a_failed_deploy_to_its_rollback(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Once master's gate passed, a red deploy job is followed by its rollback in the same run.

    Stopping at the red deploy hid whether the rollback brought prod back.
    """
    gate = REQUIRED_GREEN[0]
    deploy = dict(
        PASSED_CHECK,
        name="trigger-build / trigger-deploy / deploy",
        html_url="https://github.com/o/r/actions/runs/99/job/1400",
    )
    deploy_red = dict(deploy, conclusion="failure")
    deploy_running = dict(deploy, status="in_progress", conclusion=None)
    rollback = dict(
        PASSED_CHECK,
        name="trigger-build / trigger-deploy / rollback",
        html_url="https://github.com/o/r/actions/runs/99/job/1401",
    )
    rollback_running = dict(rollback, status="in_progress", conclusion=None)
    running = [ci_run(99, "in_progress")]
    fake = SequencedGh(
        [
            [gate, deploy_running],
            [gate, deploy_red, rollback_running],
            [gate, deploy_red, rollback],
        ],
        run_polls=[running, running, [CI_RUN]],
        job_log="",
    )
    fake.branch_prs = []
    wire(fake)

    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack", "master"]) == 1

    assert fake.check_polls == 3, "stopped at the red deploy before its rollback finished"
    out = capsys.readouterr().out
    assert "the gate passed, so this is the deploy" in out
    assert "trigger-build / trigger-deploy / deploy" in out


def test_a_branch_no_workflow_runs_on_needs_no_required_check(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGh(checks=[PASSED_CHECK])
    fake.branch_prs = []
    wire(fake)
    run_cli(monkeypatch, ["--json", "--no-stack", "feat/thing"])
    report = json.loads(capsys.readouterr().out)
    assert report["pr"] is None
    assert report["head"] == {"branch": "feat/thing", "sha": "abc123"}
    assert report["unreported_required"] == []


def test_the_open_pr_wins_over_a_newer_closed_one_on_the_same_branch(
    wire, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeGh(checks=[PASSED_CHECK])
    fake.branch_prs = [dict(OPEN_PR_NODE, number=9, state="CLOSED"), OPEN_PR_NODE]
    wire(fake)
    run_cli(monkeypatch, [])
    [lookup] = graphql_variables(api, "pullRequests(headRefName")
    assert lookup == {"owner": "o", "name": "r", "branch": "feat/thing"}
    assert [v["number"] for v in graphql_variables(api, "reviewDecision")] == [7]


def test_a_branch_whose_only_pr_merged_still_reports_that_pr(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGh(checks=[PASSED_CHECK])
    fake.branch_prs = [dict(OPEN_PR_NODE, state="MERGED")]
    wire(fake)
    assert run_cli(monkeypatch, []) == 0
    assert "PR #7 feat: a thing" in capsys.readouterr().out


def test_master_is_read_at_its_head_not_through_an_old_closed_pr_named_after_it(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: `ci:remote master` reported closed PR #420, whose fork branch was also named master."""
    fake = FakeGh(checks=[PASSED_CHECK])
    fake.branch_prs = [dict(OPEN_PR_NODE, number=420, state="CLOSED", headRefOid="0ld")]
    wire(fake)
    assert run_cli(monkeypatch, ["--no-stack", "master"]) == 0
    assert "Branch master @ f00dbabe (no PR)" in capsys.readouterr().out


def test_an_open_pr_from_a_fork_does_not_stand_in_for_the_branch(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGh(checks=[PASSED_CHECK])
    fake.branch_prs = [dict(OPEN_PR_NODE, isCrossRepository=True, headRefOid="f0rk")]
    wire(fake)
    assert run_cli(monkeypatch, ["--no-stack", "master"]) == 0
    assert "Branch master @ f00dbabe (no PR)" in capsys.readouterr().out


def test_a_pr_number_is_looked_up_by_number_not_as_a_branch(
    wire, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK]))
    assert run_cli(monkeypatch, ["#7"]) == 0
    assert graphql_variables(api, "pullRequests(headRefName") == []
    assert "PR #7 feat: a thing" in capsys.readouterr().out


# -------------------------------------------------------------------- output discipline


def test_a_green_pr_prints_a_header_and_nothing_that_looks_like_a_failure(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK, *REQUIRED_GREEN]))
    assert run_cli(monkeypatch, []) == 0
    out = capsys.readouterr().out
    assert "PR #7 feat: a thing" in out
    assert "checks: 3 pass / 0 fail / 0 pending / 0 skipped" in out
    assert "FAIL" not in out and "PEND" not in out
    assert "Nothing blocking on GitHub's side" in out


def test_advice_is_deduplicated_across_verdicts(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    second = dict(VERDICT, lane="mutation-shard-4")
    wire(
        FakeGh(
            checks=[FAILED_CHECK],
            artifacts=[{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}],
            zip_blobs={None: verdict_zip(VERDICT, second)},
        )
    )
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert out.count("Reproduce with `mise mutation:replay") == 1


def test_a_conflicting_pr_is_red_even_with_green_checks(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK], pr_meta=dict(PR_META, mergeable="CONFLICTING")))
    assert run_cli(monkeypatch, []) == 1
    assert "git merge origin/master" in capsys.readouterr().out


def test_a_conflicting_stacked_pr_names_master_as_the_other_side(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: GitHub marks a stacked PR conflicting against master even when its base merges clean."""
    stacked = dict(PR_META, baseRefName="feat/lower", mergeable="CONFLICTING")
    wire(FakeGh(checks=[PASSED_CHECK], pr_meta=stacked))
    assert run_cli(monkeypatch, ["--no-stack"]) == 1
    out = capsys.readouterr().out
    assert "git merge origin/feat/lower" in out
    assert "merge origin/master into the stack's bottom branch and up" in out


# -------------------------------------------------------------------------------- stack


STACK: dict[str, Any] = {
    "trunk": "master",
    "currentBranch": "feat/thing",
    "branches": [
        {"name": "feat/base", "isCurrent": False, "pr": {"number": 6}},
        {"name": "feat/thing", "isCurrent": True, "pr": {"number": 7}},
    ],
}


def stack_rollup(*prs: tuple[int, str]) -> dict[str, Any]:
    one_green_check = {
        "nodes": [
            {
                "commit": {
                    "statusCheckRollup": {
                        "contexts": {
                            "nodes": [
                                {
                                    "__typename": "CheckRun",
                                    "status": "COMPLETED",
                                    "conclusion": "SUCCESS",
                                }
                            ]
                        }
                    }
                }
            }
        ]
    }
    return {
        "data": {
            "repository": {
                f"p{n}": {"number": n, "baseRefName": base, "commits": one_green_check}
                for n, base in prs
            }
        }
    }


@pytest.fixture
def stacked(wire, monkeypatch: pytest.MonkeyPatch):
    """Set up a two-PR stack whose second GraphQL call returns the rollup payload."""

    def install(*prs: tuple[int, str]) -> FakeGh:
        fake = FakeGh(checks=[PASSED_CHECK])
        wire(fake, stack=STACK)
        rollup = stack_rollup(*prs)
        respond = fake.respond

        def router(req: Request) -> Reply:
            query = req.body.get("query", "") if isinstance(req.body, dict) else ""
            if req.path == "/graphql" and "mergeStateStatus" in query:
                return Reply(body=rollup)
            return respond(req)

        monkeypatch.setattr(fake, "respond", router)
        return fake

    return install


def test_the_stack_lists_every_pr_with_its_base_and_marks_the_current_one(
    stacked, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stacked((6, "master"), (7, "feat/base"))
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "   #6 feat/base" in out
    assert " * #7 feat/thing" in out
    assert "-> feat/base  ?  ?/?  0 threads  1 pass / 0 fail / 0 pending  greptile —" in out
    assert "WARNING" not in out


def test_a_pr_targeting_master_instead_of_its_stack_parent_is_warned_about(
    stacked, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stacked((6, "master"), (7, "master"))  # #7 should target feat/base
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "GitHub base is 'master' but the stack parent is 'feat/base'" in out
    assert "diff-scoped gate" in out
    assert "gh pr edit 7 --base feat/base" in out


def test_no_stack_skips_the_section_entirely(
    stacked, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stacked((6, "master"), (7, "master"))
    run_cli(monkeypatch, ["--no-stack"])
    assert "STACK" not in capsys.readouterr().out


# --------------------------------------------------------------------------------- json


def test_json_carries_the_pr_checks_verdicts_and_fallback_tails(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(
        FakeGh(
            checks=[FAILED_CHECK, PASSED_CHECK],
            artifacts=[{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}],
            zip_blobs={None: verdict_zip(VERDICT)},
        )
    )
    assert run_cli(monkeypatch, ["--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["schema_version"] == ci_remote.SCHEMA_VERSION
    assert report["pr"]["number"] == 7
    assert report["pr"]["title"] == "feat: a thing"
    assert report["pr"]["base"] == "master"
    assert report["counts"] == {
        "passed": 1,
        "failed": 1,
        "pending": 0,
        "skipped": 0,
        "error": 0,
        "timeout": 0,
    }
    assert report["verdicts"][0]["lane"] == "mutation-shard-3"
    assert report["verdicts"][0]["artifact"] == "verdict-mutation-shard-3"
    assert report["fallback_tails"] == {}
    assert report["sources"][FAILED_CHECK["name"]] == "verdict artifact verdict-mutation-shard-3"
    assert report["advice"][0].startswith("Reproduce with")


def test_json_carries_the_fallback_tail_when_there_is_no_verdict(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[FAILED_CHECK]))
    run_cli(monkeypatch, ["--json"])
    report = json.loads(capsys.readouterr().out)
    tail = report["fallback_tails"][FAILED_CHECK["name"]]
    assert tail[-1] == "ERROR: Process completed with exit code 1."
    assert report["verdicts"] == []


def test_json_prints_nothing_but_json(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK]))
    run_cli(monkeypatch, ["--json"])
    json.loads(capsys.readouterr().out)  # raises if a human line leaked onto stdout


# ----------------------------------------------------------------------- fault injection


def test_compact_json_drops_passing_checks_and_keeps_the_red_findings(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The ci:status read is the actionable core, not a smaller copy of everything."""
    wire(
        FakeGh(
            checks=[FAILED_CHECK, PASSED_CHECK],
            artifacts=[{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}],
            zip_blobs={None: verdict_zip(VERDICT)},
        )
    )
    assert run_cli(monkeypatch, ["--json", "--compact", "--no-stack"]) == 1
    report = json.loads(capsys.readouterr().out)

    assert [check["name"] for check in report["failed"]] == [FAILED_CHECK["name"]]
    assert report["verdicts"][0]["lane"] == "mutation-shard-3"
    assert report["verdicts"][0]["findings"][0]["file"] == "app/api/v1/endpoints/bot.py"
    assert report["fallback_tails"] == {}
    assert report["counts"] == {
        "passed": 1,
        "failed": 1,
        "pending": 0,
        "skipped": 0,
        "error": 0,
        "timeout": 0,
    }
    for dropped in ("checks", "sources", "stack", "runner_health"):
        assert dropped not in report, f"--compact kept {dropped}"
    assert report["pr"]["number"] == 7


def test_compact_json_keeps_a_still_running_lanes_failing_verdict(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Right after a push the red lane is still running; its uploaded findings are the answer."""
    running = dict(FAILED_CHECK, status="in_progress", conclusion=None)
    wire(
        FakeGh(
            checks=[running],
            artifacts=[{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}],
            zip_blobs={None: verdict_zip(VERDICT)},
        )
    )
    assert run_cli(monkeypatch, ["--json", "--compact", "--no-stack"]) == 1
    report = json.loads(capsys.readouterr().out)

    assert report["early_failures"] == [FAILED_CHECK["name"]]
    assert [verdict["lane"] for verdict in report["verdicts"]] == ["mutation-shard-3"]


def test_compact_json_keeps_only_the_failing_modules_of_a_red_shard(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clean = dict(SURVIVOR_MODULE, module="app/services/z.py", status="pass", survivors=[])
    wire_shard_record(wire, [SURVIVOR_MODULE, clean], SURVIVOR_LOG)
    assert run_cli(monkeypatch, ["--json", "--compact", "--no-stack"]) == 1
    report = json.loads(capsys.readouterr().out)

    (shard,) = report["shards"]
    assert [module["module"] for module in shard["modules"]] == ["app/services/y.py"]


def test_compact_json_trims_a_red_lanes_log_tail_to_its_last_lines(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    log = "".join(f"2026-09-10T21:39:{i:02d}.0000000Z step {i}\n" for i in range(40))
    wire(
        FakeGh(checks=[FAILED_CHECK], job_log=log + "2026-09-10T21:40:00.0000000Z ##[error]boom\n")
    )
    assert run_cli(monkeypatch, ["--json", "--no-stack"]) == 1
    full = json.loads(capsys.readouterr().out)["fallback_tails"][FAILED_CHECK["name"]]
    assert run_cli(monkeypatch, ["--json", "--compact", "--no-stack"]) == 1
    compact = json.loads(capsys.readouterr().out)["fallback_tails"][FAILED_CHECK["name"]]

    assert len(full) > ci_remote.COMPACT_TAIL_LINES
    assert compact == full[-ci_remote.COMPACT_TAIL_LINES :]


def test_compact_only_applies_to_json(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK]))
    with pytest.raises(SystemExit) as excinfo:
        run_cli(monkeypatch, ["--compact"])
    assert excinfo.value.code == 2
    assert "--compact only applies to --json" in capsys.readouterr().err


def test_a_pending_check_is_not_a_failure(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pending = dict(PASSED_CHECK, name="docker-image", status="in_progress", conclusion=None)
    wire(FakeGh(checks=[pending]))
    assert run_cli(monkeypatch, []) == 0
    out = capsys.readouterr().out
    assert "PEND  docker-image" in out
    assert "1 check still running" in out


def answer(monkeypatch: pytest.MonkeyPatch, fake: FakeGh, path_end: str, reply: Reply) -> None:
    """Answer every request whose path ends in path_end with reply; the rest as before."""
    respond = fake.respond
    monkeypatch.setattr(
        fake, "respond", lambda req: reply if req.path.endswith(path_end) else respond(req)
    )


def test_an_auth_failure_names_the_endpoint_and_exits_one(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answer(monkeypatch, wire(FakeGh(checks=[])), "/graphql", Reply(401, {"message": "nope"}))
    assert run_cli(monkeypatch, []) == 1
    assert "/graphql failed after 1 attempt(s) — HTTP 401" in capsys.readouterr().err


def test_a_graphql_errors_payload_exits_two_without_a_traceback(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    errors = Reply(body={"errors": [{"message": "nope"}]})
    answer(monkeypatch, wire(FakeGh(checks=[])), "/graphql", errors)
    assert run_cli(monkeypatch, []) == 2
    assert "graphql query failed" in capsys.readouterr().err


def test_a_missing_job_log_says_so_instead_of_printing_an_empty_section(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answer(monkeypatch, wire(FakeGh(checks=[FAILED_CHECK])), "/logs", Reply(404, {}))
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "no log yet" in out
    assert "logs appear once the run completes" in out


def test_an_expired_job_log_is_named_not_a_crash(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: master's head had a red job whose log GitHub answered 410, and ci:remote exited 2."""
    answer(monkeypatch, wire(FakeGh(checks=[FAILED_CHECK])), "/logs", Reply(410, {}))
    assert run_cli(monkeypatch, []) == 1
    assert "log gone: GET" in capsys.readouterr().out


def test_an_aggregate_gate_job_gets_its_own_log_not_another_lanes_verdict(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`quality-gate` slugs to no lane, so it has no verdict of its own.

    Pointing it at whatever else on the run happened to fail is misdirection —
    it once sent six mutation shards to another lane's verdict. Its log tail
    is the lane table, which names the lane that took the gate down.
    """
    gate = dict(FAILED_CHECK, name="quality-gate")
    gate_log = (
        "2026-09-10T21:52:33.9375589Z   mutation/shard-2:            fail       1 module failed\n"
        "2026-09-10T21:52:33.9393569Z ##[error]mutation/shard-2: FAIL — 1 module failed\n"
    )
    fake = wire(
        FakeGh(
            checks=[gate],
            artifacts=[{"id": 55, "name": "verdict-lint-python", "expired": False}],
            zip_blobs={None: verdict_zip(dict(VERDICT, lane="lint-python"))},
            job_log=gate_log,
        )
    )
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "  gate: quality-gate failed" in out
    assert "no failing verdict in this run's artifacts — log tail" in out
    assert "ERROR: mutation/shard-2: FAIL — 1 module failed" in out
    assert any(c.endswith("/logs") for c in fake.calls)
    # lint-python's verdict still shows, but as its own unmatched lane.
    assert "a lane failed inside a passing job" in out


# A grouped job's per-step statuses as verdict.py post-statuses writes them:
# each links to the job that ran the step.
LINT_NODE_JOB = dict(
    FAILED_CHECK, name="lint-node", html_url="https://github.com/o/r/actions/runs/99/job/1300"
)
BIOME_STATUS: dict[str, Any] = {
    "context": "ci / node / biome",
    "state": "failure",
    "description": "failed — open the job's step of the same name",
    "target_url": "https://github.com/o/r/actions/runs/99/job/1300",
}
KNIP_STATUS = dict(BIOME_STATUS, context="ci / node / dead-code", state="success")
LINT_NODE_VERDICTS = verdict_zip(
    {
        "lane": "lint-node",
        "status": "fail",
        "summary": "1 of 12 tool(s) did not pass: biome (failure)",
        "findings": [{"file": "apps/web/src/a.ts", "line": 3, "message": "noUnusedImports"}],
    }
)


def test_a_red_step_status_is_listed_under_its_red_job_not_explained_twice(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGh(
        checks=[LINT_NODE_JOB],
        artifacts=[{"id": 60, "name": "verdict-lint-node", "expired": False}],
        zip_blobs={None: LINT_NODE_VERDICTS},
    )
    fake.statuses = [BIOME_STATUS, KNIP_STATUS]
    wire(fake)
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "checks: 1 pass / 2 fail / 0 pending / 0 skipped" in out
    headers = [line for line in out.splitlines() if line.startswith("FAIL  ")]
    assert headers == ["FAIL  lint-node  [failed]  (verdict artifact verdict-lint-node)"]
    assert "  red steps: ci / node / biome" in out
    assert "apps/web/src/a.ts:3 — noUnusedImports" in out
    assert not any(c.endswith("/logs") for c in fake.calls)


def test_a_red_status_with_no_red_job_is_its_own_failure(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A status outliving a green re-run of its job must not vanish behind the job."""
    green_job = dict(LINT_NODE_JOB, conclusion="success")
    fake = FakeGh(checks=[green_job])
    fake.statuses = [BIOME_STATUS]
    wire(fake)
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert (
        "FAIL  ci / node / biome  [failed]  (lane uploaded no verdict artifact — log tail)" in out
    )
    assert "red steps:" not in out


def test_the_gate_line_reads_the_newest_quality_gate(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two runs on one head (the PR push and a full-tier dispatch) each post a gate."""
    old = dict(
        PASSED_CHECK, name="quality-gate", conclusion="failure", started_at="2026-10-24T08:00:00Z"
    )
    new = dict(PASSED_CHECK, name="quality-gate", started_at="2026-10-24T09:00:00Z")
    wire(FakeGh(checks=[new, old], job_log=""))
    run_cli(monkeypatch, [])
    assert "  gate: quality-gate passed" in capsys.readouterr().out


def test_a_red_lane_with_no_verdict_never_reads_as_nothing_blocking(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Advice was empty when only no-verdict failures existed, so a red PR read as clean."""
    wire(FakeGh(checks=[FAILED_CHECK]))
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "Nothing blocking" not in out
    assert "1 lane failed with no verdict artifact" in out
    assert "upload-verdict" in out


def test_the_shown_tail_is_trimmed_but_json_keeps_the_whole_window(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    long_log = "".join(f"2026-09-10T21:39:26.626{i:04d}Z step {i}\n" for i in range(60))
    long_log += "2026-09-10T21:39:26.6270852Z ##[error]Process completed with exit code 1.\n"
    wire(FakeGh(checks=[FAILED_CHECK], job_log=long_log))
    run_cli(monkeypatch, [])
    shown = capsys.readouterr().out
    assert "step 41" in shown and "step 40" not in shown  # last 20 of the 40-line window
    assert f"… {ci_remote.FALLBACK_TAIL_LINES - ci_remote.SHOWN_TAIL_LINES} earlier lines" in shown

    wire(FakeGh(checks=[FAILED_CHECK], job_log=long_log))
    run_cli(monkeypatch, ["--json"])
    tail = json.loads(capsys.readouterr().out)["fallback_tails"][FAILED_CHECK["name"]]
    assert len(tail) == ci_remote.FALLBACK_TAIL_LINES


# The artifact set PR #1161 run 34584038269 actually produced: one
# `verdict-test-mutation-<i>` per shard, each holding a single `mutation/shard-<i>`
# verdict with status `pass` — written before the shard's job went on to fail.
# Nothing in the run's artifacts says why any shard is red.
SHARD_ARTIFACTS = [
    {"id": 1000 + i, "name": f"verdict-test-mutation-{i}", "expired": False} for i in range(4)
]
SHARD_BLOBS = {
    1000 + i: verdict_zip({"lane": f"mutation/shard-{i}", "status": "pass", "summary": "passed"})
    for i in range(4)
}
SHARD_CHECKS = [
    dict(
        FAILED_CHECK,
        name=f"mutation (shard {i + 1}/6 (19 modules))",
        conclusion="failure" if i == 0 else "success",
        html_url=f"https://github.com/o/r/actions/runs/99/job/{1234 + i}",
    )
    for i in range(4)
]


def test_a_passing_shard_verdict_is_never_printed_as_a_failure(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`mutation/shard-1` (pass) prefix-matches the red check `mutation (shard 1/6 (19 modules))`.

    It used to render as `FAIL mutation/shard-1 [pass]` and, worse, count as
    the check's explanation — so the log tail that held the real reason was
    never fetched.
    """
    wire(FakeGh(checks=SHARD_CHECKS, artifacts=SHARD_ARTIFACTS, zip_blobs=SHARD_BLOBS))
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "[pass]" not in out
    assert "FAIL  mutation/shard-" not in out
    headers = [line for line in out.splitlines() if line.startswith("FAIL  ")]
    assert headers == [
        "FAIL  mutation (shard 1/6 (19 modules))  [failed]  "
        "(no failing verdict in this run's artifacts — log tail)"
    ]


def test_a_red_check_with_only_passing_verdicts_falls_back_to_the_log_and_says_so(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(FakeGh(checks=SHARD_CHECKS, artifacts=SHARD_ARTIFACTS, zip_blobs=SHARD_BLOBS))
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "no failing verdict in this run's artifacts — log tail" in out
    assert "see the lanes below" not in out, "there are no failing lanes below to see"
    assert "ERROR: mutation failed for: app/api/v1/endpoints/bot.py" in out
    assert "actions/jobs/1234/logs" in " ".join(fake.calls)


def test_the_lane_uploaded_nothing_wording_is_reserved_for_a_run_with_no_verdicts(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[FAILED_CHECK], artifacts=[]))
    run_cli(monkeypatch, [])
    assert "lane uploaded no verdict artifact — log tail" in capsys.readouterr().out


# Run 34586506166 (PR #1175): `mutation (shard 3/6 (21 modules))` is red, and the
# only artifact that explains it is `verdict-test-mutation-2` — matrix value 2,
# which no slug of "mutation (shard 3/6 (21 modules))" will ever produce. It carries 21
# per-module verdicts (one `fail` with a file:line) plus a `mutation/shard-2`
# rollup whose summary is a pointer to the log and nothing else.
SHARD_3_CHECK: dict[str, Any] = {
    "name": "mutation (shard 3/6 (21 modules))",
    "status": "completed",
    "conclusion": "failure",
    "html_url": "https://github.com/o/r/actions/runs/99/job/1234",
    "app": {"slug": "github-actions"},
}
CONVERSATION_SERVICE_VERDICT: dict[str, Any] = {
    "lane": "mutation/app/services/conversation_service.py",
    "status": "fail",
    "summary": "1 changed line(s) no test reaches in app/services/conversation_service.py",
    "findings": [
        {
            "file": "apps/api/app/services/conversation_service.py",
            "line": 446,
            "message": "no mapped test executes this changed line, so no mutant on it could ever be killed",
        }
    ],
    "advice": [
        "Write a test that executes apps/api/app/services/conversation_service.py:446 "
        "and asserts what it does."
    ],
}
SHARD_2_ROLLUP: dict[str, Any] = {
    "lane": "mutation/shard-2",
    "status": "fail",
    "summary": "the lane failed and has not adopted the verdict contract — "
    "its reason is only in this job's log",
    "findings": [],
    "advice": ["Open this job's log."],
}
SHARD_2_PASS: dict[str, Any] = {
    "lane": "mutation/app/core/stream_manager.py",
    "status": "pass",
    "summary": "every mutant on the changed lines of app/core/stream_manager.py was killed",
    "findings": [],
}


def wire_shard_3(wire) -> FakeGh:
    return wire(
        FakeGh(
            checks=[SHARD_3_CHECK],
            artifacts=[{"id": 77, "name": "verdict-test-mutation-2", "expired": False}],
            zip_blobs={
                None: verdict_zip(SHARD_2_PASS, CONVERSATION_SERVICE_VERDICT, SHARD_2_ROLLUP)
            },
        )
    )


def test_compact_json_never_brings_back_a_rollup_its_shard_already_claimed(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The findings-less shard rollup is spoken for; only the file:line verdict is the answer."""
    wire_shard_3(wire)
    assert run_cli(monkeypatch, ["--json", "--compact", "--no-stack"]) == 1
    report = json.loads(capsys.readouterr().out)

    assert [v["lane"] for v in report["verdicts"]] == [CONVERSATION_SERVICE_VERDICT["lane"]]


def test_a_shards_verdicts_are_attributed_to_it_by_matrix_index(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire_shard_3(wire)
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert (
        "FAIL  mutation (shard 3/6 (21 modules))  [failed]  (verdict artifact verdict-test-mutation-2)"
        in out
    )
    assert "mutation/app/services/conversation_service.py  [fail]" in out
    assert "apps/api/app/services/conversation_service.py:446 — no mapped test executes" in out
    # It is the check's own finding now, not a stray.
    assert "no matching check run" not in out
    # And the log tail is not needed.
    assert not any(c.endswith("/logs") for c in fake.calls)


def test_the_content_free_shard_rollup_does_not_bury_the_finding(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire_shard_3(wire)
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "its reason is only in this job's log" not in out
    assert "mutation/shard-2" not in out
    assert "Open this job's log." not in out
    assert "Write a test that executes" in out  # the real advice survives


def test_a_passing_per_module_verdict_stays_out_of_the_failure_section(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire_shard_3(wire)
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "stream_manager" not in out


def test_matrix_index_matching_needs_a_shared_word_not_just_a_number() -> None:
    """`verdict-anything-else-2` must not claim `mutation (shard 3/6 (19 modules))`."""
    assert ci_remote.matrix_index("mutation (shard 3/6 (21 modules))") == 2
    assert ci_remote.matrix_index("quality-gate") is None
    assert ci_remote.artifact_index("verdict-test-mutation-2") == ("test-mutation", 2)
    assert ci_remote.artifact_index("verdict-test-mutation-plan") is None

    right = {"lane": "mutation/x.py", "artifact": "verdict-test-mutation-2"}
    wrong_name = {"lane": "other/x.py", "artifact": "verdict-unrelated-thing-2"}
    wrong_index = {"lane": "mutation/x.py", "artifact": "verdict-test-mutation-4"}
    assert ci_remote.verdict_matches(right, "mutation (shard 3/6 (21 modules))")
    assert not ci_remote.verdict_matches(wrong_name, "mutation (shard 3/6 (21 modules))")
    assert not ci_remote.verdict_matches(wrong_index, "mutation (shard 3/6 (21 modules))")


# --------------------------------------------------------------- mutation shard records

# What run 34586506166's `mutation-log-2` artifact holds: shard.verdict.json's
# per-module records beside the shard.log they were read from. The log is the
# only thing that separates "mutmut died" from "the suite is weak".
NO_STATE_LOG = (
    "app/services/x.py\n"
    "E       Failed: Timeout >45.0s\n"
    "E       Failed: Timeout >45.0s\n"
    "MUTATION RUN FAILED (no state produced) — see mutmut's output above.\n"
)
SURVIVOR_LOG = "MUTATION FAILED — 1 mutant survived\n"

ERROR_MODULE: dict[str, Any] = {
    "module": "app/services/x.py",
    "path": "apps/api/app/services/x.py",
    "status": "error",
    "survivors": [],
    "gap_lines": [],
    "reason": "app/services/x.py exited 1 without reaching a verdict — see shard.log",
}
SURVIVOR_MODULE: dict[str, Any] = {
    "module": "app/services/y.py",
    "path": "apps/api/app/services/y.py",
    "status": "survivors",
    "survivors": [
        {
            "name": "y_ǁCǁm__mutmut_13",
            "function": "charge",
            "file": "apps/api/app/services/y.py",
            "line": 212,
            "change": "`amount > 0` -> `amount >= 0`",
            "diff": "",
        }
    ],
    "gap_lines": [],
    "reason": None,
}


def shard_zip(modules: list[dict[str, Any]], log: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("shard.verdict.json", json.dumps({"modules": modules}))
        archive.writestr("shard.log", log)
    return buffer.getvalue()


def wire_shard_record(wire, modules: list[dict[str, Any]], log: str) -> FakeGh:
    return wire(
        FakeGh(
            checks=[SHARD_3_CHECK],
            artifacts=[{"id": 88, "name": "mutation-log-2", "expired": False}],
            zip_blobs={88: shard_zip(modules, log)},
        )
    )


def test_a_shard_that_produced_no_state_says_so_and_says_it_is_safe_to_rerun(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An errored module used to read like a test gap; it is an oversubscribed box."""
    fake = wire_shard_record(wire, [ERROR_MODULE], NO_STATE_LOG)
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "(shard record mutation-log-2)" in out
    assert (
        "app/services/x.py  error — mutmut produced no state (2 tests hit the per-test timeout); "
        "no survivors; safe to re-run" in out
    )
    assert "its reason is only in this job's log" not in out
    assert not any(c.endswith("/logs") for c in fake.calls), "log fetched despite a shard record"
    assert "--rerun-timeouts" in out


def test_a_survivor_names_the_line_and_the_change_rather_than_the_mutant_id(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire_shard_record(wire, [SURVIVOR_MODULE], SURVIVOR_LOG)
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert (
        "app/services/y.py  survivors: apps/api/app/services/y.py:212 — "
        "`amount > 0` -> `amount >= 0`" in out
    )
    # A survivor is never safe to re-run, so the offer must not appear.
    assert "--rerun-timeouts" not in out


def test_a_passing_module_stays_out_of_the_shard_record_section(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    passed = dict(ERROR_MODULE, module="app/core/ok.py", status="pass")
    wire_shard_record(wire, [passed, ERROR_MODULE], NO_STATE_LOG)
    run_cli(monkeypatch, [])
    assert "app/core/ok.py" not in capsys.readouterr().out


def test_a_one_module_shard_finds_its_record_by_the_module_its_row_names(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`mutation (app/services/x.py (services))` carries no N/M position to match by."""
    check = dict(FAILED_CHECK, name="mutation (app/services/x.py (services))")
    wire(
        FakeGh(
            checks=[check],
            artifacts=[
                {"id": 88, "name": "mutation-log-0", "expired": False},
                {"id": 89, "name": "mutation-log-1", "expired": False},
            ],
            zip_blobs={
                88: shard_zip([SURVIVOR_MODULE], SURVIVOR_LOG),
                89: shard_zip([ERROR_MODULE], NO_STATE_LOG),
            },
        )
    )
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "(shard record mutation-log-1)" in out
    assert "app/services/x.py  error — mutmut produced no state" in out
    assert "app/services/y.py" not in out


def test_rerun_timeouts_reruns_the_failed_jobs_when_nothing_survived(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire_shard_record(wire, [ERROR_MODULE], NO_STATE_LOG)
    assert run_cli(monkeypatch, ["--rerun-timeouts"]) == 0
    posts = [c for c in fake.calls if c.endswith("/rerun-failed-jobs")]
    assert posts == ["/repos/o/r/actions/runs/99/rerun-failed-jobs"]
    assert "re-ran the failed jobs of run 99" in capsys.readouterr().out


def test_a_refused_rerun_exits_one_and_names_the_endpoint(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire_shard_record(wire, [ERROR_MODULE], NO_STATE_LOG)
    answer(monkeypatch, fake, "/rerun-failed-jobs", Reply(403, {"message": "forbidden"}))
    assert run_cli(monkeypatch, ["--rerun-timeouts"]) == 1
    assert "rerun-failed-jobs failed after 1 attempt(s) — HTTP 403" in capsys.readouterr().err


def test_rerun_timeouts_refuses_when_a_mutant_actually_survived(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A re-run cannot turn a surviving mutant green; it only spends the box."""
    wire_shard_record(wire, [SURVIVOR_MODULE], SURVIVOR_LOG)
    assert run_cli(monkeypatch, ["--rerun-timeouts"]) == 1
    out = capsys.readouterr().out
    assert "refusing" in out
    assert "mutation (shard 3/6 (21 modules))" in out


def test_rerun_timeouts_refuses_when_one_module_died_and_another_had_a_survivor(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A shard can produce no state for one module and still prove a test gap in another."""
    wire_shard_record(wire, [ERROR_MODULE, SURVIVOR_MODULE], NO_STATE_LOG)
    assert run_cli(monkeypatch, ["--rerun-timeouts"]) == 1
    assert "refusing" in capsys.readouterr().out


def test_rerun_timeouts_on_a_green_pr_reruns_nothing(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK]))
    assert run_cli(monkeypatch, ["--rerun-timeouts"]) == 0
    assert "nothing is failing" in capsys.readouterr().out


# --------------------------------------------------------------------------- stack mode

GREPTILE_BODY = (
    '<h2><a href="https://app.greptile.com/api/retrigger?id=1">x</a>Confidence Score: 4/5</h2>\n'
    "<sub>Reviews (1) · Last reviewed commit: "
    '["feat: a thing"](https://github.com/o/r/commit/abc123def4567890)</sub>'
)


def rich_pr(number: int, base: str, head: str) -> dict[str, Any]:
    """One stack PR as the enriched GraphQL returns it."""
    return {
        "number": number,
        "baseRefName": base,
        "headRefOid": head,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "BLOCKED",
        "reviewThreads": {"nodes": [{"isResolved": False}, {"isResolved": True}]},
        "comments": {
            "nodes": [
                {"author": {"login": "coderabbitai"}, "body": "Confidence Score: 1/5"},
                {"author": {"login": "greptile-apps"}, "body": GREPTILE_BODY},
            ]
        },
        "commits": {
            "nodes": [
                {
                    "commit": {
                        "statusCheckRollup": {
                            "contexts": {
                                "nodes": [
                                    {
                                        "__typename": "CheckRun",
                                        "name": "biome",
                                        "status": "COMPLETED",
                                        "conclusion": "FAILURE",
                                    },
                                    {
                                        "__typename": "CheckRun",
                                        "name": "dead-code",
                                        "status": "COMPLETED",
                                        "conclusion": "SUCCESS",
                                    },
                                ]
                            }
                        }
                    }
                }
            ]
        },
    }


@pytest.fixture
def rich_stack(wire, monkeypatch: pytest.MonkeyPatch):
    """Set up a two-PR stack whose rollup carries merge state, threads, lanes and Greptile."""

    def install(*prs: tuple[int, str, str]) -> FakeGh:
        fake = FakeGh(checks=[PASSED_CHECK])
        wire(fake, stack=STACK)
        payload = {"data": {"repository": {f"p{n}": rich_pr(n, b, h) for n, b, h in prs}}}
        respond = fake.respond

        def router(req: Request) -> Reply:
            # The stack query is the one asking for mergeStateStatus; the PR-state
            # query never does. Counting calls would mis-route --stack, which
            # makes no PR-state call at all.
            query = req.body.get("query", "") if isinstance(req.body, dict) else ""
            if req.path == "/graphql" and "mergeStateStatus" in query:
                return Reply(body=payload)
            return respond(req)

        monkeypatch.setattr(fake, "respond", router)
        return fake

    return install


def test_stack_mode_prints_one_line_per_pr_with_everything_needed_to_pick_one(
    rich_stack, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rich_stack((6, "master", "abc123def4567890"), (7, "feat/base", "abc123def4567890"))
    assert run_cli(monkeypatch, ["--stack"]) == 1  # biome is red on both
    out = capsys.readouterr().out
    assert " * #7 feat/thing" in out
    assert "abc123def" in out
    assert "MERGEABLE/BLOCKED" in out
    assert "1 thread" in out
    assert "1 pass / 1 fail / 0 pending" in out
    assert "greptile 4/5 @abc123def" in out
    assert "failing: biome" in out
    # Stack mode is the stack and nothing else.
    assert "PR #7 feat: a thing" not in out
    assert "ADVICE" not in out


def test_a_greptile_score_against_an_older_commit_is_marked_stale(
    rich_stack, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A 4/5 on a sha two pushes old says nothing about the head."""
    rich_stack((6, "master", "0000000000000000"), (7, "feat/base", "0000000000000000"))
    run_cli(monkeypatch, ["--stack"])
    assert "greptile 4/5 @abc123def STALE" in capsys.readouterr().out


def test_stack_json_carries_the_same_fields_the_line_shows(
    rich_stack, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rich_stack((6, "master", "abc123def4567890"), (7, "feat/base", "abc123def4567890"))
    run_cli(monkeypatch, ["--stack", "--json"])
    report = json.loads(capsys.readouterr().out)
    row = next(r for r in report["stack"] if r["pr"] == 7)
    assert row["head_sha"] == "abc123def4567890"
    assert row["mergeable"] == "MERGEABLE"
    assert row["merge_state_status"] == "BLOCKED"
    assert row["unresolved_threads"] == 1
    assert row["counts"]["passed"] == 1
    assert row["counts"]["failed"] == 1
    assert row["failing_lanes"] == ["biome"]
    assert row["greptile"] == {
        "score": 4,
        "out_of": 5,
        "commit": "abc123def4567890",
        "commit_url": "https://github.com/o/r/commit/abc123def4567890",
    }


def test_stack_mode_refuses_to_be_combined_with_another_mode(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, ["--stack", "--watch"])
    assert exc.value.code == 2
    assert "its own mode" in capsys.readouterr().err


# ------------------------------------------------------------------------ runner health


def health(**over: Any) -> dict[str, Any]:
    """`runner.py health` output for a box with room to spare."""
    base: dict[str, Any] = {
        "is_runner_host": True,
        "listeners": {"online": 11, "busy": 3, "idle": 8, "registered": 11},
        "loadavg": {"1m": 4.0, "5m": 5.0, "15m": 6.0},
        "threads": 16,
        "cpu_slots": {"dir": "/run/gaia-ci/cpu-slots", "total": 16, "held": 4, "available": 12},
        "processes": {"mutmut": 1, "pytest": 2, "runner_listeners": 11},
    }
    return {**base, **over}


def test_a_queued_lane_on_a_thrashing_box_says_the_box_is_the_problem(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Load far above the thread count is a box to wait for, not a pool to grow."""
    wire(FakeGh(checks=[PASSED_CHECK]))
    loaded = health(loadavg={"1m": 31.0, "5m": 28.0, "15m": 24.0})
    monkeypatch.setattr(ci_remote, "runner_health", lambda: loaded)
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "BOX: BOX OVERSUBSCRIBED" in out
    assert "load 31.0/28.0/24.0 on 16 threads" in out
    assert "cpu slots 4/16 held" in out
    assert "1 mutmut, 2 pytest" in out


def test_a_quiet_box_with_every_listener_busy_blames_the_github_pool(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The opposite cause, and the opposite fix: more listeners, not less load."""
    wire(FakeGh(checks=[PASSED_CHECK]))
    saturated = health(listeners={"online": 11, "busy": 11, "idle": 0, "registered": 11})
    monkeypatch.setattr(ci_remote, "runner_health", lambda: saturated)
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "GITHUB POOL SATURATED" in out
    assert "BOX OVERSUBSCRIBED" not in out


def test_a_box_with_room_says_so_rather_than_implying_a_problem(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK]))
    monkeypatch.setattr(ci_remote, "runner_health", lambda: health())
    run_cli(monkeypatch, [])
    assert "BOX: box has headroom" in capsys.readouterr().out


def test_off_the_box_the_line_is_absent_rather_than_empty(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A laptop's load average says nothing about CI, so it says nothing."""
    wire(FakeGh(checks=[PASSED_CHECK]))
    run_cli(monkeypatch, [])
    assert "BOX:" not in capsys.readouterr().out


def test_runner_health_stays_silent_when_the_host_is_not_the_runner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The script answers `is_runner_host: false` off the box; that is a None here."""

    class Proc:
        returncode = 0
        stdout = json.dumps(health(is_runner_host=False))

    monkeypatch.setattr(ci_remote.subprocess, "run", lambda *_a, **_k: Proc())
    assert ci_remote.runner_health() is None


def test_a_health_probe_that_fails_is_not_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """A diagnostic must never be able to fail the command it is decorating."""

    class Proc:
        returncode = 2
        stdout = "not json"

    monkeypatch.setattr(ci_remote.subprocess, "run", lambda *_a, **_k: Proc())
    assert ci_remote.runner_health() is None


# Run 35128539215 (PR #1241): every shard produced "no state", nothing
# survived, and NOT ONE test hit the per-test timeout — the suite simply
# failed inside the mutation workdir with an AssertionError. Reading that as
# "safe to re-run" is a wrong answer that costs half an hour of the box.
NO_TIMEOUT_LOG = (
    "MUTATION RUN FAILED (no state produced) — see mutmut's output above.\n"
    "AssertionError: assert [] == ['unknown']\n"
)


def test_no_state_without_a_single_timeout_is_not_safe_to_rerun(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire_shard_record(wire, [ERROR_MODULE], NO_TIMEOUT_LOG)
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "no test hit the per-test timeout" in out
    assert "a re-run will not help" in out
    assert "safe to re-run" not in out
    assert "--rerun-timeouts" not in out
    assert fake  # the artifact was read rather than the job log


def test_rerun_timeouts_refuses_a_shard_that_never_hit_the_timeout(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire_shard_record(wire, [ERROR_MODULE], NO_TIMEOUT_LOG)
    assert run_cli(monkeypatch, ["--rerun-timeouts"]) == 1
    assert "refusing" in capsys.readouterr().out


def test_only_the_newest_upload_of_a_shard_name_is_read(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`gh run rerun --failed` re-uploads the same artifact NAME into the same run.

    Run 35128539215 carried three generations of four shards, the older ones
    with zero modules; reading the first match printed the empty one.
    """
    wire(
        FakeGh(
            checks=[SHARD_3_CHECK],
            artifacts=[
                {
                    "id": 1,
                    "name": "mutation-log-2",
                    "expired": False,
                    "created_at": "2026-09-16T19:19:00Z",
                },
                {
                    "id": 2,
                    "name": "mutation-log-2",
                    "expired": False,
                    "created_at": "2026-09-16T21:04:50Z",
                },
            ],
            zip_blobs={
                1: shard_zip([], ""),
                2: shard_zip([SURVIVOR_MODULE], SURVIVOR_LOG),
            },
        )
    )
    run_cli(monkeypatch, [])
    out = capsys.readouterr().out
    assert "app/services/y.py  survivors:" in out
    assert "log tail" not in out, "the stale empty upload won and sent the reader to the log"


# ------------------------------------------------------------------------------- watch


class SequencedGh(FakeGh):
    """Serves the next check set on each check-runs poll, repeating the last one."""

    def __init__(
        self,
        polls: list[list[dict[str, Any]]],
        run_polls: list[list[dict[str, Any]]] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(checks=polls[0], **kwargs)
        self.polls = polls
        # The head's Actions runs as each poll sees them, in step with polls; None keeps the default.
        self.run_polls = run_polls
        self.check_polls = 0

    def respond(self, req: Request) -> Reply:
        if req.path.endswith("/check-runs"):
            self.checks = self.polls[min(self.check_polls, len(self.polls) - 1)]
            self.check_polls += 1
        if self.run_polls and req.path.endswith("/actions/runs"):
            self.workflow_runs = self.run_polls[min(self.check_polls, len(self.run_polls) - 1)]
        return super().respond(req)


PENDING_CHECK: dict[str, Any] = dict(
    PASSED_CHECK, name="test-python", status="in_progress", conclusion=None
)


class FakeClock:
    """ci_remote's clock: a sleep advances it, so a watch that never settles ends at --max-wait."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ci_remote, "time", FakeClock())


def test_fail_fast_stops_at_the_first_red_check_and_prints_its_failure(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(
        SequencedGh(
            [[PENDING_CHECK], [FAILED_CHECK, PENDING_CHECK], [FAILED_CHECK, PASSED_CHECK]],
            artifacts=[{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}],
            zip_blobs={None: verdict_zip(VERDICT)},
        )
    )
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 1
    out = capsys.readouterr().out
    assert fake.check_polls == 2, "kept polling after a check went red"
    assert "stopping at the first failure" in out
    assert "app/api/v1/endpoints/bot.py:212" in out


def test_without_fail_fast_watch_waits_for_every_check_to_finish(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(
        SequencedGh(
            [
                [PENDING_CHECK],
                [FAILED_CHECK, PENDING_CHECK],
                [FAILED_CHECK, PASSED_CHECK, *REQUIRED_GREEN],
            ]
        )
    )
    assert run_cli(monkeypatch, ["--watch", "--no-stack"]) == 1
    assert fake.check_polls == 3
    assert "stopping at the first failure" not in capsys.readouterr().out


class MasterMovesGh(SequencedGh):
    """Master's head moves to a green commit once the watch has read the first one."""

    NEXT_HEAD = "b0b"

    def respond(self, req: Request) -> Reply:
        if f"/commits/{self.NEXT_HEAD}/check-runs" in req.path:
            return Reply(body={"check_runs": [*REQUIRED_GREEN, PASSED_CHECK]})
        if req.path.endswith("/actions/runs") and self.NEXT_HEAD in str(req.query):
            return Reply(body={"workflow_runs": [CI_RUN]})
        reply = super().respond(req)
        if req.path.endswith("/check-runs"):
            self.branch_heads["master"] = self.NEXT_HEAD
        return reply


def test_ci_watch_master_returns_its_failed_deploy_after_master_moves_on(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A later green master commit must not replace the failed deploy the watch is waiting out."""
    gate = REQUIRED_GREEN[0]
    deploy_red = dict(
        PASSED_CHECK,
        name="trigger-build / trigger-deploy / deploy",
        conclusion="failure",
        html_url="https://github.com/o/r/actions/runs/99/job/1400",
    )
    rollback = dict(
        PASSED_CHECK,
        name="trigger-build / trigger-deploy / rollback",
        html_url="https://github.com/o/r/actions/runs/99/job/1401",
    )
    rollback_running = dict(rollback, status="in_progress", conclusion=None)
    fake = MasterMovesGh(
        [[gate, deploy_red, rollback_running], [gate, deploy_red, rollback]],
        run_polls=[[ci_run(99, "in_progress")], [CI_RUN]],
        job_log="",
    )
    fake.branch_prs = []
    wire(fake)

    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack", "master"]) == 1

    assert "/repos/o/r/commits/b0b/check-runs" not in fake.calls
    assert "trigger-build / trigger-deploy / deploy" in capsys.readouterr().out


def test_fail_fast_on_a_green_run_waits_for_it_to_finish_and_exits_zero(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = wire(SequencedGh([[PENDING_CHECK], [PENDING_CHECK], [PASSED_CHECK, *REQUIRED_GREEN]]))
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 0
    assert fake.check_polls == 3


def test_a_watch_started_before_the_run_registers_any_check_keeps_waiting(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: right after a push the head had no checks yet, and the watch exited green on it."""
    live = ci_run(99, "in_progress")
    fake = wire(
        SequencedGh(
            [[], [], [PENDING_CHECK], [PASSED_CHECK, *REQUIRED_GREEN]],
            run_polls=[[], [], [live], [CI_RUN]],
        )
    )
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 0
    assert fake.check_polls == 4


def test_a_pr_watch_exits_green_once_its_required_checks_passed_with_a_non_required_check_still_pending(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: ci:watch hung on stacked PRs 2313/2314/2316/2319 with quality-gate green."""
    stuck = dict(PENDING_CHECK, name="queued-on-removed-runner-label")
    fake = wire(SequencedGh([[stuck, *REQUIRED_GREEN]]))
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 0
    assert fake.check_polls == 1
    assert "gate: quality-gate passed" in capsys.readouterr().out


def test_a_pr_watch_recommends_no_further_wait_once_it_is_ready_to_merge(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: the green watch's own advice sent the user back to ci:watch, which exits at once."""
    stuck = dict(PENDING_CHECK, name="queued-on-removed-runner-label")
    wire(SequencedGh([[stuck, *REQUIRED_GREEN]]))
    run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"])
    assert "still running: `mise ci:watch" not in capsys.readouterr().out


def test_a_recovery_watch_keeps_waiting_while_a_check_still_blocks_merge(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a green gate ended the non-fail-fast watch with a merge-blocking red check still running."""
    stuck = dict(PENDING_CHECK, name="queued-on-removed-runner-label")
    fake = wire(SequencedGh([[stuck, FAILED_CHECK, *REQUIRED_GREEN]]))
    run_cli(monkeypatch, ["--watch", "--no-stack"])
    assert fake.check_polls > 1


def test_a_watch_does_not_settle_until_every_required_check_has_reported(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: 12 georgetown watches exited green on poll 1 with `0 pass / 0 fail / 0 pending / 1 skipped`."""
    skipped = dict(PASSED_CHECK, name="changelog-sync", conclusion="skipped")
    fake = wire(SequencedGh([[skipped], [skipped, PENDING_CHECK], [skipped, *REQUIRED_GREEN]]))
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 0
    assert fake.check_polls == 3
    assert "gate: quality-gate passed" in capsys.readouterr().out


def test_a_head_whose_lanes_finished_before_the_gate_exists_is_not_nothing_blocking(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK]))
    run_cli(monkeypatch, ["--no-stack"])
    out = capsys.readouterr().out
    assert "Nothing blocking" not in out
    assert "Required Validate PR Title, quality-gate not reported yet: `mise ci:watch" in out


def test_compact_json_names_the_required_checks_not_reported_yet(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK]))
    run_cli(monkeypatch, ["--json", "--compact", "--no-stack"])
    report = json.loads(capsys.readouterr().out)
    assert report["unreported_required"] == ["Validate PR Title", "quality-gate"]


DEFERRED_STATUS = {
    "context": "ci / stack / deferred",
    "state": "pending",
    "description": "stacked below #3; full CI runs when this PR becomes the top or next to merge",
    "target_url": "https://github.com/o/r/actions/runs/99",
}


def test_a_deferred_stacked_pr_says_why_its_gate_never_reports(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(FakeGh(checks=[PASSED_CHECK]))
    fake.statuses = [DEFERRED_STATUS]
    run_cli(monkeypatch, ["--no-stack"])
    out = capsys.readouterr().out
    assert "CI is deferred (stacked below #3;" in out
    assert "still running: `mise ci:watch" not in out
    # A push the child still contains is deferred again.
    assert "push to run it now" not in out


def test_a_deferral_from_a_superseded_run_does_not_stop_the_run_that_replaced_it(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A reopen starts run 100 on the same head; run 99's deferral is history.
    fake = wire(FakeGh(checks=[PASSED_CHECK]))
    fake.statuses = [DEFERRED_STATUS]
    fake.workflow_runs = [ci_run(99, "completed", "success"), ci_run(100, "in_progress")]
    run_cli(monkeypatch, ["--json", "--compact", "--no-stack"])
    assert json.loads(capsys.readouterr().out)["deferred"] is None


def test_a_deferral_marker_left_after_the_full_gate_reported_is_not_a_deferral(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The full run could not clear the marker; its real quality-gate still reported.
    fake = wire(FakeGh(checks=[PASSED_CHECK, *REQUIRED_GREEN]))
    fake.statuses = [DEFERRED_STATUS]
    run_cli(monkeypatch, ["--json", "--compact", "--no-stack"])
    assert json.loads(capsys.readouterr().out)["deferred"] is None


def test_a_watch_on_a_deferred_pr_stops_at_once_instead_of_waiting_out_its_budget(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(SequencedGh([[PASSED_CHECK]]))
    fake.statuses = [DEFERRED_STATUS]
    assert run_cli(monkeypatch, ["--watch", "--no-stack", "--max-wait", "3600"]) == 1
    assert "watch: CI on this PR is deferred — stacked below #3" in capsys.readouterr().out


def test_a_watch_out_of_time_names_the_required_check_that_never_reported(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(SequencedGh([[PASSED_CHECK]]))
    assert run_cli(monkeypatch, ["--watch", "--no-stack", "--max-wait", "1"]) == 1
    assert "(Validate PR Title, quality-gate never reported)" in capsys.readouterr().out


def test_a_watch_that_runs_out_of_time_is_not_green(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    wire(SequencedGh([[PENDING_CHECK]]))
    assert run_cli(monkeypatch, ["--watch", "--no-stack", "--max-wait", "1"]) == 1


def test_fail_fast_does_not_stop_at_a_red_check_that_does_not_block_merge(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: a red react-doctor or SonarCloud ended ci:watch ~40s in, long before quality-gate."""
    fake = wire(
        SequencedGh(
            [
                [REACT_DOCTOR_RED, SONAR_RED, PENDING_CHECK],
                [REACT_DOCTOR_RED, SONAR_RED, PENDING_CHECK],
                [REACT_DOCTOR_RED, SONAR_RED, PASSED_CHECK, *REQUIRED_GREEN],
            ]
        )
    )
    run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"])
    out = capsys.readouterr().out
    assert fake.check_polls == 3, "stopped on a check merge does not wait for"
    assert "stopping at the first failure" not in out
    assert "FAIL  react-doctor  [not required for merge]" in out


def test_a_red_check_merge_does_not_wait_for_leaves_a_green_watch_green(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: pr:ship failed after a green deploy because SonarCloud was red on master."""
    wire(SequencedGh([[REACT_DOCTOR_RED, SONAR_RED, PASSED_CHECK, *REQUIRED_GREEN]]))
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 0
    assert "FAIL  SonarCloud Code Analysis  [not required for merge]" in capsys.readouterr().out


def test_a_failed_deploy_in_its_own_workflow_run_still_fails_the_watch(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dispatched build.yml deploy is not a gate run, but its failure is the ship's."""
    deploy_job = dict(
        FAILED_CHECK,
        name="trigger-deploy",
        html_url="https://github.com/o/r/actions/runs/88/job/8801",
    )
    fake = wire(SequencedGh([[deploy_job, *REQUIRED_GREEN]]))
    fake.workflow_runs = [CI_RUN, workflow_run(88, 4, "Docker Build & Push", "build.yml")]
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack", "master"]) == 1


def test_a_red_lane_of_the_gates_workflow_trips_fail_fast_before_the_gate_job_exists(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = wire(SequencedGh([[REACT_DOCTOR_RED, PENDING_CHECK], [FAILED_CHECK, PENDING_CHECK]]))
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 1
    assert fake.check_polls == 2


def test_a_stacked_pr_is_gated_by_the_checks_its_trunk_requires(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    red_title = dict(
        REACT_DOCTOR_RED,
        name="Validate PR Title",
        html_url="https://github.com/o/r/actions/runs/55/job/5501",
    )
    fake = wire(
        SequencedGh(
            [[REACT_DOCTOR_RED, PENDING_CHECK], [red_title, PENDING_CHECK]],
            pr_meta=dict(PR_META, baseRefName="feat/parent"),
        )
    )
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 1
    assert fake.check_polls == 2


def test_compact_json_says_which_red_checks_do_not_block_merge(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[FAILED_CHECK, REACT_DOCTOR_RED, SONAR_RED]))
    run_cli(monkeypatch, ["--json", "--compact", "--no-stack"])
    failed = {c["name"]: c["blocks_merge"] for c in json.loads(capsys.readouterr().out)["failed"]}
    assert failed == {
        "mutation (shard 3/6 (19 modules))": True,
        "react-doctor": False,
        "SonarCloud Code Analysis": False,
    }


def test_a_fail_fast_stop_never_advises_the_watch_that_would_stop_on_the_same_failure(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: ci:watch 1463 stopped on lint-python and advised `mise ci:watch 1463` for its 8 pending lanes."""
    wire(SequencedGh([[FAILED_CHECK, PENDING_CHECK]]))
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 1
    out = capsys.readouterr().out
    assert "`mise ci:watch" not in out
    assert "1 check still running behind the failure: `mise ci:remote --watch feat/thing`" in out


def test_a_green_pr_with_running_checks_still_advises_ci_watch(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(FakeGh(checks=[PASSED_CHECK, PENDING_CHECK]))
    run_cli(monkeypatch, ["--no-stack"])
    assert "1 check still running: `mise ci:watch feat/thing`" in capsys.readouterr().out


def test_the_watch_line_counts_the_red_check_that_stopped_it(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: ci:watch 1735 printed `0 failed, 3 pending` and then stopped at the first failure."""
    wire(
        SequencedGh(
            [[RUNNING_LINT, PENDING_CHECK]],
            artifacts=[{"id": 70, "name": "verdict-lint-python", "expired": False}],
            zip_blobs={70: verdict_zip(EARLY_VERDICT)},
        )
    )
    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 1
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("watch[1]"))
    assert ": 1 failed (1 still running), 1 pending " in line


def ci_run(run_id: int, status: str, conclusion: str | None = None) -> dict[str, Any]:
    return {
        "id": run_id,
        "workflow_id": 394732533,
        "name": "CI",
        "path": ".github/workflows/ci.yml",
        "status": status,
        "conclusion": conclusion,
        "html_url": f"https://github.com/o/r/actions/runs/{run_id}",
    }


def job_in(check: dict[str, Any], run_id: int) -> dict[str, Any]:
    return dict(check, html_url=f"https://github.com/o/r/actions/runs/{run_id}/job/{run_id + 1}")


SUPERSEDED_GATE = job_in(dict(FAILED_CHECK, name="quality-gate"), 98)


def test_a_superseded_runs_failed_gate_does_not_stop_the_watch(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: a stacked push started two CI runs on one head, and the cancelled one's gate read as red."""
    cancelled = ci_run(98, "completed", "cancelled")
    fake = SequencedGh(
        [
            [SUPERSEDED_GATE, job_in(PENDING_CHECK, 99)],
            [SUPERSEDED_GATE, job_in(PASSED_CHECK, 99), *REQUIRED_GREEN],
        ],
        run_polls=[
            [cancelled, ci_run(99, "in_progress")],
            [cancelled, ci_run(99, "completed", "success")],
        ],
        job_log="",
    )
    wire(fake)

    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 0
    assert fake.check_polls == 2
    assert "FAIL" not in capsys.readouterr().out


def test_a_running_jobs_own_red_status_still_stops_the_watch(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lane posts its statuses before it ends; a sibling job starting later must not hide them."""
    lane = dict(
        PENDING_CHECK,
        name="lint-node",
        html_url="https://github.com/o/r/actions/runs/99/job/1300",
        started_at="2026-12-18T23:10:00Z",
    )
    later = dict(
        PENDING_CHECK,
        name="coverage",
        html_url="https://github.com/o/r/actions/runs/99/job/1500",
        started_at="2026-12-18T23:12:00Z",
    )
    fake = SequencedGh([[lane, later]], run_polls=[[ci_run(99, "in_progress")]], job_log="")
    fake.statuses = [dict(BIOME_STATUS, updated_at="2026-12-18T23:11:00Z")]
    wire(fake)

    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 1
    assert fake.check_polls == 1


class JobStartsBetweenReads(FakeGh):
    """Lists the lane's check only once the status endpoint has been read, as when it starts in between."""

    def __init__(self, lane: dict[str, Any], **kwargs: Any) -> None:
        super().__init__(checks=[], **kwargs)
        self.lane = lane
        self.check_polls = 0

    def respond(self, req: Request) -> Reply:
        if req.path.endswith("/check-runs"):
            self.check_polls += 1
        if req.path.endswith("/status"):
            self.checks = [self.lane]
        return super().respond(req)


def test_a_job_starting_between_the_reads_keeps_its_red_status(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane = dict(
        PENDING_CHECK, name="lint-node", html_url="https://github.com/o/r/actions/runs/99/job/1300"
    )
    fake = JobStartsBetweenReads(lane, job_log="")
    fake.workflow_runs = [ci_run(99, "in_progress")]
    fake.statuses = [BIOME_STATUS]
    wire(fake)

    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 1
    assert fake.check_polls == 1, "the first poll hid the running job's red status"


def test_a_rerun_jobs_older_attempt_status_does_not_stop_the_watch(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: re-running a red job left its first attempt's red status on the head, and the watch stopped on it."""
    rerun = dict(
        PENDING_CHECK,
        name="ts-build-test",
        html_url="https://github.com/o/r/actions/runs/99/job/1400",
        started_at="2026-12-18T23:20:00Z",
    )
    fake = SequencedGh(
        [[rerun], [dict(rerun, status="completed", conclusion="success"), *REQUIRED_GREEN]],
        run_polls=[[ci_run(99, "in_progress")], [ci_run(99, "completed", "success")]],
    )
    fake.statuses = [
        dict(
            BIOME_STATUS,
            context="ci / build / seo",
            target_url="https://github.com/o/r/actions/runs/99/job/1300",
            updated_at="2026-12-18T23:16:00Z",
        )
    ]
    wire(fake)

    run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"])

    assert fake.check_polls == 2, capsys.readouterr().out


def test_the_newest_run_with_no_job_listed_yet_is_pending(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    title = job_in(dict(PASSED_CHECK, name="Validate PR Title"), 97)
    cancelled = ci_run(98, "completed", "cancelled")
    fake = SequencedGh(
        [
            [SUPERSEDED_GATE, title],
            [SUPERSEDED_GATE, title, job_in(PASSED_CHECK, 99), *REQUIRED_GREEN],
        ],
        run_polls=[
            [cancelled, ci_run(99, "queued")],
            [cancelled, ci_run(99, "completed", "success")],
        ],
    )
    wire(fake)

    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 0
    assert fake.check_polls == 2, "settled green before the live run listed a job"


def test_a_live_run_with_one_job_passed_is_still_pending(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job waiting on needs (the gate) has no check yet, so a live run's one passed job is not green."""
    gate = dict(
        PASSED_CHECK, name="quality-gate", html_url="https://github.com/o/r/actions/runs/99/job/101"
    )
    fake = SequencedGh(
        [[job_in(PASSED_CHECK, 99)], [job_in(PASSED_CHECK, 99), gate, REQUIRED_GREEN[1]]],
        run_polls=[[ci_run(99, "in_progress")], [ci_run(99, "completed", "success")]],
    )
    wire(fake)

    assert run_cli(monkeypatch, ["--watch", "--fail-fast", "--no-stack"]) == 0
    assert fake.check_polls == 2, "settled green while the run was still in progress"


def test_a_newest_run_that_never_started_a_job_still_reports_its_failure(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGh(checks=[SUPERSEDED_GATE], job_log="")
    fake.workflow_runs = [
        ci_run(98, "completed", "cancelled"),
        ci_run(99, "completed", "startup_failure"),
    ]
    wire(fake)

    assert run_cli(monkeypatch, ["--no-stack"]) == 1
    assert "FAIL  CI  [error]" in capsys.readouterr().out


class RunEndsMidSnapshot(FakeGh):
    """The run's gate fails and the run completes the moment the first of the two reads returns."""

    def respond(self, req: Request) -> Reply:
        out = super().respond(req)
        if req.path.endswith(("/check-runs", "/actions/runs")):
            self.checks = [
                job_in(PASSED_CHECK, 99),
                dict(
                    FAILED_CHECK,
                    name="quality-gate",
                    html_url="https://github.com/o/r/actions/runs/99/job/101",
                ),
            ]
            self.workflow_runs = [ci_run(99, "completed", "failure")]
        return out


def test_a_run_that_fails_between_the_two_reads_is_never_green(
    wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = RunEndsMidSnapshot(checks=[job_in(PASSED_CHECK, 99)], job_log="")
    fake.workflow_runs = [ci_run(99, "in_progress")]
    wire(fake)

    assert run_cli(monkeypatch, ["--no-stack"]) != 0


def test_the_stack_rollup_skips_a_superseded_runs_checks() -> None:
    def node(run_id: int, conclusion: str) -> dict[str, Any]:
        return {
            "__typename": "CheckRun",
            "name": "quality-gate",
            "status": "COMPLETED",
            "conclusion": conclusion,
            "checkSuite": {
                "workflowRun": {"databaseId": run_id, "workflow": {"databaseId": 394732533}}
            },
        }

    status = {
        "__typename": "StatusContext",
        "context": "ci / node / biome",
        "state": "FAILURE",
        "targetUrl": "https://github.com/o/r/actions/runs/98/job/5",
    }
    rollup = {"contexts": {"nodes": [node(98, "FAILURE"), status, node(99, "SUCCESS")]}}
    pr_state = {"commits": {"nodes": [{"commit": {"statusCheckRollup": rollup}}]}}

    assert ci_remote.rollup_contexts(pr_state) == [("quality-gate", "passed")]


def test_a_cancelled_run_with_no_replacement_still_shows_its_failures(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(FakeGh(checks=[SUPERSEDED_GATE], job_log=""))
    fake.workflow_runs = [ci_run(98, "completed", "cancelled")]

    assert run_cli(monkeypatch, ["--no-stack"]) == 1
    assert "FAIL  quality-gate" in capsys.readouterr().out


def test_a_cancelled_run_newer_than_its_passed_twin_is_the_one_reported(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    passed_gate = job_in(dict(PASSED_CHECK, name="quality-gate"), 97)
    fake = wire(FakeGh(checks=[passed_gate, SUPERSEDED_GATE], job_log=""))
    fake.workflow_runs = [ci_run(97, "completed", "success"), ci_run(98, "completed", "cancelled")]

    assert run_cli(monkeypatch, ["--no-stack"]) == 1
    assert "FAIL  quality-gate" in capsys.readouterr().out


def test_fail_fast_without_watch_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, ["--fail-fast"])
    assert exc.value.code == 2
    assert "only applies to --watch" in capsys.readouterr().err


# ------------------------------------------------------------- read while the job still runs
# A check's verdict is uploaded the moment it fails; its job (and the run whose
# end releases the log) can go on for half an hour. The finding is the answer.

RUNNING_LINT = dict(PASSED_CHECK, name="lint-python", status="in_progress", conclusion=None)
EARLY_VERDICT: dict[str, Any] = {
    "lane": "lint-python/tool-pins",
    "status": "fail",
    "summary": "tool-pins: 2 finding(s) (exit 1)",
    "findings": [
        {
            "file": "apps/api/app/services/sandbox/local_sandbox.Dockerfile",
            "line": 1,
            "message": "hardcodes a python version: 'python:3.12'",
        },
        {
            "file": "tools/lints/test_check_tool_pins.py",
            "line": 40,
            "message": "FAILED tools/lints/test_check_tool_pins.py::test_real_tree_is_consistent",
            "detail": "AssertionError: 1 violation\nassert 1 == 0\n--\nthird\nfourth",
        },
        {"file": "", "line": 0, "message": "npm ERR! code ERESOLVE"},
    ],
    "advice": [],
}


def test_a_running_jobs_failing_verdict_is_printed_in_full_and_reds_the_exit(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(
        FakeGh(
            checks=[RUNNING_LINT],
            artifacts=[{"id": 70, "name": "verdict-lint-python", "expired": False}],
            zip_blobs={70: verdict_zip(EARLY_VERDICT)},
        )
    )
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "FAIL  lint-python  [still running" in out
    assert "PEND  lint-python" not in out
    # Every finding, with its first three detail lines and no fourth.
    assert "apps/api/app/services/sandbox/local_sandbox.Dockerfile:1 — hardcodes" in out
    assert "tools/lints/test_check_tool_pins.py:40 — FAILED" in out
    assert "AssertionError: 1 violation" in out
    assert "fourth" not in out
    # A finding the tool gave no location prints as its message, not as ":0".
    assert "    npm ERR! code ERESOLVE" in out
    assert ":0" not in out


def test_a_rerun_job_ignores_the_failing_verdict_of_its_previous_attempt(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: after `gh run rerun --failed` the watch exited red on attempt 1's verdict."""
    rerun = dict(RUNNING_LINT, started_at="2026-11-12T16:31:09Z")
    wire(
        FakeGh(
            checks=[rerun],
            artifacts=[
                {
                    "id": 70,
                    "name": "verdict-lint-python",
                    "expired": False,
                    "created_at": "2026-11-12T16:22:00Z",
                }
            ],
            zip_blobs={70: verdict_zip(EARLY_VERDICT)},
        )
    )
    assert run_cli(monkeypatch, []) == 0
    out = capsys.readouterr().out
    assert "[still running" not in out
    assert "verdict with no matching check run" not in out
    assert "PEND  lint-python" in out


def test_a_verdict_uploaded_by_the_current_attempt_still_reds_a_running_job(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rerun = dict(RUNNING_LINT, started_at="2026-11-12T16:31:09Z")
    wire(
        FakeGh(
            checks=[rerun],
            artifacts=[
                {
                    "id": 70,
                    "name": "verdict-lint-python",
                    "expired": False,
                    "created_at": "2026-11-12T16:33:00Z",
                }
            ],
            zip_blobs={70: verdict_zip(EARLY_VERDICT)},
        )
    )
    assert run_cli(monkeypatch, []) == 1
    assert "FAIL  lint-python  [still running" in capsys.readouterr().out


def test_a_rerun_shard_ignores_its_stale_rollup_when_a_passed_sibling_shares_the_lane(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: shard 2's lane prefix kept shard 3's attempt-1 rollup alive after a rerun."""
    rerun = dict(
        SHARD_3_CHECK, status="in_progress", conclusion=None, started_at="2026-11-12T16:31:09Z"
    )
    sibling = dict(
        SHARD_3_CHECK,
        name="mutation (shard 2/6 (20 modules))",
        conclusion="success",
        html_url="https://github.com/o/r/actions/runs/99/job/1233",
        started_at="2026-11-12T16:00:00Z",
    )
    wire(
        FakeGh(
            checks=[rerun, sibling],
            artifacts=[
                {
                    "id": 77,
                    "name": "verdict-test-mutation-2",
                    "expired": False,
                    "created_at": "2026-11-12T16:22:00Z",
                }
            ],
            zip_blobs={77: verdict_zip(SHARD_2_ROLLUP)},
        )
    )
    assert run_cli(monkeypatch, []) == 0
    assert "[still running" not in capsys.readouterr().out


def test_a_running_job_with_no_failing_verdict_is_only_pending(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    passing = dict(EARLY_VERDICT, status="pass", findings=[])
    wire(
        FakeGh(
            checks=[RUNNING_LINT],
            artifacts=[{"id": 71, "name": "verdict-lint-python", "expired": False}],
            zip_blobs={71: verdict_zip(passing)},
        )
    )
    assert run_cli(monkeypatch, []) == 0
    out = capsys.readouterr().out
    assert "PEND  lint-python" in out
    assert "FAIL" not in out


def test_a_watch_downloads_each_uploaded_verdict_once(wire) -> None:
    fake = wire(
        FakeGh(
            checks=[RUNNING_LINT],
            artifacts=[{"id": 72, "name": "verdict-lint-python", "expired": False}],
            zip_blobs={72: verdict_zip(EARLY_VERDICT)},
        )
    )
    repo = ci_remote.Repo("o", "r", 10, ci_remote.GitHub.from_env())
    for _ in range(3):
        ci_remote.snapshot_once(repo, ci_remote.Target("feat/thing", 7), with_stack=False)
    assert sum(1 for call in fake.calls if call.endswith("/72/zip")) == 1


# ------------------------------------------------------------------ transient GitHub errors
# `mise ci:watch` died on one `GET .../artifacts/13965539937/zip -> HTTP 503` (2026-11-12).


class FlakyZip(SequencedGh):
    """The artifact download answers with status for every request made while poll N is running."""

    def __init__(self, *args: Any, status: int, during_poll: int, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.status = status
        self.during_poll = during_poll

    def respond(self, req: Request) -> Reply:
        if req.path.endswith("/zip") and self.check_polls == self.during_poll:
            self.calls.append(req.path)
            return Reply(self.status, {"message": "unavailable"})
        return super().respond(req)


def flaky_zip(status: int, during_poll: int = 1) -> FlakyZip:
    return FlakyZip(
        [[RUNNING_LINT], [PASSED_CHECK, *REQUIRED_GREEN]],
        status=status,
        during_poll=during_poll,
        artifacts=[{"id": 72, "name": "verdict-lint-python", "expired": False}],
        zip_blobs={72: verdict_zip(dict(EARLY_VERDICT, status="pass", findings=[]))},
    )


def test_an_outage_that_outlasts_the_retries_skips_one_poll_not_the_watch(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = wire(flaky_zip(503))
    assert run_cli(monkeypatch, ["--watch", "--no-stack"]) == 0
    assert fake.check_polls == 2
    assert sum(1 for call in fake.calls if call.endswith("/72/zip")) == 3, "retried, then skipped"
    assert "watch[1]" in capsys.readouterr().err


def test_a_5xx_is_retried_inside_the_read(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeGh(
        checks=[FAILED_CHECK],
        artifacts=[{"id": 55, "name": "verdict-mutation-shard-3", "expired": False}],
        zip_blobs={None: verdict_zip(VERDICT)},
    )
    outages = [Reply(502, {}), Reply(429, {}, headers={"Retry-After": "0"})]
    respond = fake.respond
    monkeypatch.setattr(
        fake,
        "respond",
        lambda req: outages.pop(0) if req.path.endswith("/zip") and outages else respond(req),
    )
    wire(fake)
    assert run_cli(monkeypatch, ["--no-stack"]) == 1
    assert "app/api/v1/endpoints/bot.py:212" in capsys.readouterr().out


def test_a_permanent_error_still_ends_the_watch(
    wire, no_sleep: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Not a 404: a verdict zip that 404s was replaced mid-read, and is listed again.
    fake = wire(flaky_zip(422))
    assert run_cli(monkeypatch, ["--watch", "--no-stack"]) == 2
    assert fake.check_polls == 1
    assert "/actions/artifacts/72/zip failed after 1 attempt(s) — HTTP 422" in (
        capsys.readouterr().err
    )


# ------------------------------------------------------------- failures under --json
# `mise ci:status 1784` once printed nothing: the failure went to a discarded stderr.


class RejectsCheckRuns(FakeGh):
    def respond(self, req: Request) -> Reply:
        if req.path.endswith("/check-runs"):
            self.calls.append(req.path)
            return Reply(422, {"message": "Validation Failed"})
        return super().respond(req)


def test_a_failed_read_under_json_still_prints_its_reason_on_stdout(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire(RejectsCheckRuns(checks=[]))
    assert run_cli(monkeypatch, ["--json", "--compact", "--no-stack"]) == 2
    failure = json.loads(capsys.readouterr().out)
    assert "check-runs" in failure["error"]
    assert "HTTP 422" in failure["error"]
    assert failure["exit_code"] == 2


def test_a_terminated_read_under_json_says_so_on_stdout(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An outer `timeout` sends SIGTERM; the reader still learns why the report is missing."""
    wire(FakeGh(checks=[PASSED_CHECK]))
    previous = signal.getsignal(signal.SIGTERM)

    def terminated(*_args: Any, **_kwargs: Any) -> tuple[dict, int]:
        os.kill(os.getpid(), signal.SIGTERM)
        raise AssertionError("SIGTERM did not interrupt the read")

    monkeypatch.setattr(ci_remote, "snapshot_once", terminated)
    try:
        code = run_cli(monkeypatch, ["--json", "--compact", "--no-stack"])
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert code == 143
    assert "SIGTERM" in json.loads(capsys.readouterr().out)["error"]


# PR #2236, run 48911647478: the runner ran out of threads while a contract test set up its
# Mongo client, so the clean stats run "failed" on two errors that are the box, not the code.
RUNNER_FAULT_LOG = (
    "=== app/services/x.py ===\n"
    "tests/contracts/test_conversation_entries_migration.py::test_a_card ERROR [ 88%]\n"
    "    _start_new_thread(self._bootstrap, ())\n"
    "RuntimeError: can't start new thread\n"
    "ERROR tests/contracts/test_conversation_entries_migration.py::test_a_card"
    " - RuntimeError: can't start new thread\n"
    "MUTATION RUN FAILED (no state produced) — see mutmut's output above.\n"
)


def test_no_state_from_a_runner_fault_is_safe_to_rerun(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    wire_shard_record(wire, [ERROR_MODULE], RUNNER_FAULT_LOG)
    assert run_cli(monkeypatch, []) == 1
    out = capsys.readouterr().out
    assert "runner fault (RuntimeError: can't start new thread)" in out
    assert "re-run once, and if it repeats the tests are leaking that resource" in out
    assert "a re-run will not help" not in out


def test_a_runner_fault_in_one_module_never_relabels_another_modules_failure(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: one module's thread error made every errored module in the shard read as one."""
    other = {**ERROR_MODULE, "module": "app/services/z.py", "path": "apps/api/app/services/z.py"}
    log = (
        f"{RUNNER_FAULT_LOG}"
        "=== app/services/z.py ===\n"
        "tests/unit/test_z.py::test_z FAILED [ 50%]\n"
        "AssertionError: assert [] == ['unknown']\n"
        "MUTATION RUN FAILED (no state produced) — see mutmut's output above.\n"
    )
    wire_shard_record(wire, [ERROR_MODULE, other], log)
    assert run_cli(monkeypatch, []) == 1
    lines = {
        line.split()[0]: line
        for line in capsys.readouterr().out.splitlines()
        if "  error — " in line
    }
    assert "runner fault" in lines["app/services/x.py"]
    assert "runner fault" not in lines["app/services/z.py"]
    assert "a re-run will not help" in lines["app/services/z.py"]


def _error_lines(out: str) -> dict[str, str]:
    """Key each errored module's line by what precedes its verdict: the module, plus its part."""
    lines: dict[str, str] = {}
    for line in out.splitlines():
        if "  error — " in line:
            lines[line.split("  error — ")[0].strip()] = line
    return lines


def test_a_runner_fault_in_one_part_never_relabels_another_part_of_that_module(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Parts of one module share its log marker; the part line in each section tells them apart."""
    first = {**ERROR_MODULE, "part": "1/2"}
    second = {**ERROR_MODULE, "part": "2/2"}
    log = (
        "=== app/services/x.py ===\n"
        "part 1/2, estimated 60s, mutmut cap 300s\n"
        "RuntimeError: can't start new thread\n"
        "MUTATION RUN FAILED (no state produced) — see mutmut's output above.\n"
        "=== app/services/x.py ===\n"
        "part 2/2, estimated 60s, mutmut cap 300s\n"
        "AssertionError: assert [] == ['unknown']\n"
        "MUTATION RUN FAILED (no state produced) — see mutmut's output above.\n"
    )
    wire_shard_record(wire, [first, second], log)
    assert run_cli(monkeypatch, []) == 1
    lines = _error_lines(capsys.readouterr().out)
    assert "runner fault" in lines["app/services/x.py (part 1/2)"]
    assert "a re-run will not help" in lines["app/services/x.py (part 2/2)"]


def test_one_modules_timeouts_never_relabel_another_modules_runner_fault(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    other = {**ERROR_MODULE, "module": "app/services/z.py", "path": "apps/api/app/services/z.py"}
    log = (
        "=== app/services/x.py ===\n"
        "E       Failed: Timeout >45.0s\n"
        "MUTATION RUN FAILED (no state produced) — see mutmut's output above.\n"
        "=== app/services/z.py ===\n"
        "RuntimeError: can't start new thread\n"
        "MUTATION RUN FAILED (no state produced) — see mutmut's output above.\n"
    )
    wire_shard_record(wire, [ERROR_MODULE, other], log)
    assert run_cli(monkeypatch, []) == 1
    lines = _error_lines(capsys.readouterr().out)
    assert "hit the per-test timeout" in lines["app/services/x.py"]
    assert "runner fault" in lines["app/services/z.py"]


def test_a_section_that_fails_a_test_of_its_own_never_reads_as_a_runner_fault(
    wire, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The shard-record fallback must agree with the verdict: name the failing test, not a re-run."""
    log = (
        "=== app/services/x.py ===\n"
        "RuntimeError: can't start new thread\n"
        "FAILED tests/unit/test_x.py::test_kinds - assert [] == ['unknown']\n"
        "ERROR tests/contracts/test_m.py::test_a_card - RuntimeError: can't start new thread\n"
        "MUTATION RUN FAILED (no state produced) — see mutmut's output above.\n"
    )
    wire_shard_record(wire, [ERROR_MODULE], log)
    assert run_cli(monkeypatch, []) == 1
    line = _error_lines(capsys.readouterr().out)["app/services/x.py"]
    assert "runner fault" not in line
    assert "a re-run will not help" in line
