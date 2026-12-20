#!/usr/bin/env python3
"""mise ci:remote [branch|PR#] — why this PR is red, in one command.

Prints the PR's gate state (`quality-gate`, the one required check) and then,
for every non-green check, the failure itself: the lane's machine-readable verdict artifact when the lane uploaded one,
otherwise the relevant tail of the job log (anchored on the last ``##[error]``,
because a GitHub job log ends in post-job cleanup, not in the failure).

Verdict artifacts are downloadable while the run is still in progress; job logs
are not ("logs will be available when it is complete"), which is why the
artifact is the preferred source.

A mutation shard gets a third source: its `mutation-log-N` artifact, which is
the only thing that separates a surviving mutant (a test gap, with a line and
a change) from mutmut dying with nothing to show — and, among those, the box
killing tests at the per-mutant cap (a re-run away from green) from the suite
simply failing in the mutation workdir (a re-run away from the same assertion
error). `--rerun-timeouts` acts on the first and refuses the other two.

A grouped job (lint-node, lint-python, ...) posts each of its checks as a
`ci / <area> / <check>` commit status linked to the job. Those statuses are
read with the check runs, and a red one is listed under its red job rather than
explained twice.

`--watch` polls until checks go terminal (bounded), printing transitions;
a GitHub outage that outlasts lib/github.py's retries skips that poll, not the watch.
`--fail-fast` stops it at the first red check that blocks merge (a check the
base's ruleset requires, or a job of the same workflow run, such as a lane
quality-gate needs) and prints that failure. Other red checks (react-doctor,
SonarCloud) are printed as not required for merge and the watch keeps going.
It settles only once every check the base requires has reported: quality-gate
is created after the last lane it needs, so "nothing pending" alone is not done.
`mise ci:watch` is `--watch --fail-fast --max-wait 3600`.
A branch with no PR (master) is read at its head commit (a watch keeps the one it began on), gated by the
required checks a push to it runs. Once they pass, a red job is the deploy's,
and --fail-fast waits for its run (the rollback) instead of stopping. Under --json a failed read prints
{"error", "exit_code"} on stdout, so a reader discarding stderr sees why.
`--stack` prints the gh stack alone, one line per PR.
`--verbose` adds full finding details, passing lanes, and the source used.
`--json` emits the same report as one object.
`--compact` (with --json) trims it to what a reader must act on: red lanes,
their verdicts and failing modules, and the last log lines. `mise ci:status`
is `--json --compact --no-stack` — the one read a polling agent needs.

Exit codes: 0 = no failed checks and no conflicts (pending is NOT failure);
            1 = at least one failed check or conflicting branch;
            2 = usage/auth/config error.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from fnmatch import fnmatch
from http import HTTPStatus
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from types import FrameType
from typing import TypedDict
from urllib.parse import quote
import zipfile

import yaml

sys.path.insert(0, str(__file__.rsplit("/", 1)[0]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from gaia_gh import PR_NUMBER_RE, current_branch, eprint, exit_code, parse_repo, resolve_pr
from lib.github import GitHub, GitHubError, field_of
from lib.mutation_report import failures_beside_runner_fault, runner_fault, split_shard_log
from runner import STACK_STATUS_CONTEXT

SCHEMA_VERSION = 2
MAX_CHECK_PAGES = 6  # 100/page -> up to 600 check runs; plenty for any PR
MAX_PARALLEL_FETCHES = 8
TRUNK = "master"
VERDICT_RELIST_ATTEMPTS = 3
VERDICT_PREFIX = "verdict-"
FALLBACK_TAIL_LINES = 40  # kept in --json; the human render shows the last SHOWN_TAIL_LINES
SHOWN_TAIL_LINES = 20
DETAIL_PREVIEW_LINES = 3
# A finding's message and detail lines are clipped to this in the human render
# (`--verbose` and `--json` keep them whole): one long assertion must not wrap
# into a screenful and push the next failing test out of view.
SHOWN_LINE_CHARS = 220
MAX_CHECK_PAGE_SIZE = 100
FAILING = ("failed", "error", "timeout")
# The one required check: ci.yml's aggregate over every gated job.
GATE_CHECK = "quality-gate"
# Image build and deploy workflows: a red job in one is the ship failing, even
# when the run is a dispatch of its own rather than a job of the gate's run.
DEPLOY_WORKFLOW_GLOBS = (".github/workflows/build.yml", ".github/workflows/deploy-*.yml")
REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
# The app slug a commit status is filed under once it is read as a check.
STATUS_APP = "commit-status"
VERDICT_BAD = ("fail", "error", "timed_out")
ERROR_MARK = "ERROR: "
COUNT_KEYS = ("passed", "failed", "pending", "skipped", "error", "timeout")

CONCLUSION_MAP = {
    "success": "passed",
    "failure": "failed",
    "neutral": "skipped",
    "skipped": "skipped",
    "cancelled": "skipped",
    "timed_out": "timeout",
    "action_required": "error",
    "startup_failure": "error",
    "stale": "skipped",
}

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# `gh run view --log` prefixes every line with "job\tstep\ttimestamp ".
RUNVIEW_PREFIX_RE = re.compile(r"^[^\t]*\t[^\t]*\t\d{4}-\d{2}-\d{2}T[\d:.]+Z\s?")
# `gh api .../jobs/{id}/logs` prefixes every line with an ISO timestamp.
TS_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z\s?")
NOISE_RE = re.compile(r"^##\[(?:group|endgroup|debug|section|start-action|end-action)\b")
# `test_x PASSED [ 34%]` — pytest's -vv progress. Never why a job went red.
PYTEST_PASS_RE = re.compile(r"\s(?:PASSED|SKIPPED|XFAIL|XPASS)\s+\[\s*\d+%\]$")
RUN_ID_RE = re.compile(r"/actions/runs/(\d+)")
JOB_ID_RE = re.compile(r"/job/(\d+)")
SLUG_RE = re.compile(r"[^a-z0-9]+")
# "mutation (shard 3/6 (21 modules))" — a packed shard renders its 1-based position.
MATRIX_POSITION_RE = re.compile(r"\b(\d+)\s*/\s*(\d+)\b")
# "mutation (app/x.py (services))" — ci.yml's mutation row is `mutation (<label>)`,
# the label one module or `shard N/M (K modules)` (scripts/ci/mutation.py plan).
MUTATION_CHECK_RE = re.compile(r"^mutation \((?P<label>.+?)(?: \(services\))?\)$")
# "verdict-test-mutation-2" — the uploader folds the 0-based matrix value in.
ARTIFACT_INDEX_RE = re.compile(r"-(\d+)$")
# Greptile edits ONE comment per PR, so the newest of its comments is the whole
# review. 20 is enough for its comment to be inside the window on a PR that has
# also collected coderabbit, sonar, cloudflare and github-actions chatter.
STACK_COMMENT_WINDOW = 20
# The mutation shards' second artifact: shard.log beside shard.verdict.json,
# which carries every module's outcome and every survivor's line and change.
MUTATION_LOG_PREFIX = "mutation-log-"
SHARD_RECORD_MEMBER = "shard.verdict.json"
SHARD_LOG_MEMBER = "shard.log"
# What mutmut prints when it produced no result at all (scripts/ci/mutation.py).
NO_STATE_MARK = "MUTATION RUN FAILED (no state produced)"
# pytest-timeout's own line, one per test killed at MUTANT_TEST_TIMEOUT.
PYTEST_TIMEOUT_RE = re.compile(r"Timeout >\d+(?:\.\d+)?s")
# The line a split module's log section opens with (mutation.py writes it after the marker).
PART_LINE_RE = re.compile(r"(?:\s*\n)*part (?P<part>\d+/\d+), ")
# A module outcome that is a test weakness, not an infrastructure casualty.
MUTATION_WEAKNESS = ("survivors", "gap")
RUNNER_HEALTH_TIMEOUT_S = 20
# Load per thread past which the box is thrashing rather than working. The
# 15-min average was measured at ~18.5 on 16 threads (2.3x) while the same PR
# took 11.3 min loaded against 3.6 min idle; 1.5x is the shoulder before that.
OVERSUBSCRIBED_LOAD_RATIO = 1.5
GREPTILE_SCORE_RE = re.compile(r"Confidence Score:\s*(\d+)\s*/\s*(\d+)")
GREPTILE_COMMIT_RE = re.compile(r"Last reviewed commit:.*?\]\((\S*?/commit/([0-9a-f]{7,40}))\)")


class Finding(TypedDict, total=False):
    file: str
    line: int
    message: str
    detail: str


class Verdict(TypedDict, total=False):
    lane: str
    status: str
    summary: str
    findings: list[Finding]
    advice: list[str]
    artifact: str
    run_id: int
    created_at: str | None


class Shard(TypedDict):
    """One mutation shard's replay artifact, plus what its log says about why."""

    artifact: str
    run_id: int
    index: int | None
    modules: list[dict]
    timeout_hits: int
    no_state: bool
    #: Each module part's own log section, by section_key; a log with no markers has none.
    sections: dict[str, SectionEvidence]


class SectionEvidence(TypedDict):
    """What one module part's section of a shard log says about why it failed."""

    timeout_hits: int
    runner_fault: str | None


class Check(TypedDict):
    name: str
    app: str
    status: str
    url: str | None
    run_id: int | None
    job_id: int | None
    started_at: str | None
    completed_at: str | None
    blocks_merge: bool


@dataclass(frozen=True)
class MergeGate:
    """The check names merge requires, and the workflow runs whose jobs feed them."""

    required: frozenset[str]
    run_ids: frozenset[int]

    def blocks(self, name: str, run_id: int | None) -> bool:
        return name in self.required or run_id in self.run_ids


class Greptile(TypedDict):
    """The last Greptile review on a PR, and the commit it actually read."""

    score: int | None
    out_of: int | None
    commit: str | None
    commit_url: str | None


class StackRow(TypedDict):
    branch: str
    pr: int | None
    head_sha: str | None
    base: str | None
    expected_base: str
    is_current: bool
    mergeable: str | None
    merge_state_status: str | None
    unresolved_threads: int
    counts: dict[str, int]
    failing_lanes: list[str]
    greptile: Greptile
    base_mismatch: bool


@dataclass(frozen=True)
class Repo:
    """Where to ask, how long a `gh` subprocess may take, and the client every API read goes through."""

    owner: str
    name: str
    timeout_s: int
    github: GitHub = field(compare=False, repr=False)
    # An artifact id names one immutable upload (a job's mid-run re-upload gets
    # a new id), so `--watch` downloads each verdict once, not on every poll.
    artifacts: dict[int, bytes] = field(default_factory=dict, compare=False, repr=False)

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.name}"

    def api(self, suffix: str) -> str:
        return f"repos/{self.owner}/{self.name}/{suffix}"


@dataclass(frozen=True)
class Options:
    """The flags, parsed and validated once."""

    as_json: bool
    compact: bool
    verbose: bool
    watch: bool
    fail_fast: bool
    with_stack: bool
    stack_only: bool
    rerun_timeouts: bool
    interval: int
    max_wait: int
    timeout_s: int


class CiRemoteError(Exception):
    """A read ci:remote cannot finish; main prints why, on stdout too under --json."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Target:
    """What a snapshot reads: an open PR's head, or a branch's head when it has no PR (master)."""

    branch: str
    pr_number: int | None
    # A watch pins the branch head it started on, so master moving on cannot hide that commit's deploy.
    sha: str | None = None


def slug(text: str) -> str:
    return SLUG_RE.sub("-", text.lower()).strip("-")


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def empty_counts() -> dict[str, int]:
    return dict.fromkeys(COUNT_KEYS, 0)


# --------------------------------------------------------------------- PR + check runs


def fetch_pr_state(repo: Repo, pr_number: int) -> dict:
    """One GraphQL round trip: PR meta + review state + unresolved thread count."""
    query = """
query($owner:String!,$name:String!,$number:Int!){
  repository(owner:$owner,name:$name){ pullRequest(number:$number){
    number title url headRefOid baseRefName headRefName isDraft mergeable reviewDecision
    reviewThreads(first:100){ totalCount nodes{ isResolved } }
  } } }
"""
    variables = {"owner": repo.owner, "name": repo.name, "number": pr_number}
    return repo.github.graphql(query, variables)["repository"]["pullRequest"]


def fetch_branch_head(repo: Repo, branch: str) -> str | None:
    """Return the branch's head commit on origin; None when origin has no such branch."""
    try:
        doc = repo.github.get(repo.api(f"branches/{quote(branch, safe='')}"))
    except GitHubError as err:
        if err.status == HTTPStatus.NOT_FOUND:
            return None
        raise
    return field_of(field_of(doc, "commit", dict), "sha", str)


def resolve_target(repo: Repo, selector: str) -> Target:
    """Pick what to read: the selector's PR, or its branch head when no PR stands for the branch.

    A closed PR, or a fork's PR that only shares the branch name (master), stands
    for the branch only while the branch still points at that PR's head.
    """
    pr = resolve_pr(repo.github, repo.owner, repo.name, selector)
    if pr is None:
        return Target(selector, None)
    if PR_NUMBER_RE.fullmatch(selector) or (pr.is_open and not pr.from_fork):
        return Target(selector, pr.number)
    head = fetch_branch_head(repo, selector)
    return Target(selector, pr.number if head in (None, pr.head_sha) else None)


def fetch_pages(repo: Repo, path: str, key: str, query: str = "") -> tuple[list[dict], bool]:
    """Collect key's items across a paged GET of path. Returns (items, truncated)."""
    items: list[dict] = []
    endpoint = repo.api(path)
    for page in range(1, MAX_CHECK_PAGES + 1):
        url = f"{endpoint}?{query}per_page={MAX_CHECK_PAGE_SIZE}&page={page}"
        batch = repo.github.get(url).get(key, [])
        items.extend(batch)
        if len(batch) < MAX_CHECK_PAGE_SIZE:
            return items, False
    return items, True


def run_id_of(url: str | None) -> int | None:
    match = RUN_ID_RE.search(url or "")
    return int(match.group(1)) if match else None


def job_id_of(url: str | None) -> int | None:
    match = JOB_ID_RE.search(url or "")
    return int(match.group(1)) if match else None


def superseded_runs(runs: list[tuple[int, int]]) -> set[int]:
    """Return the run ids a newer run of the same workflow replaced, from (run id, workflow id) pairs.

    One push can start two runs of a workflow on one commit (ci.yml's
    concurrency comment says when). The newer one cancels the older, whose
    gate then fails on lanes that never ran: that verdict is not the PR's.
    """
    newest: dict[int, int] = {}
    for run_id, workflow_id in runs:
        newest[workflow_id] = max(run_id, newest.get(workflow_id, run_id))
    return {run_id for run_id, workflow_id in runs if run_id != newest[workflow_id]}


def live_checks(raw: list[dict], workflow_runs: list[dict], gate: MergeGate) -> list[Check]:
    """Normalise the head's checks from each workflow's newest run.

    A newest run also reports as itself while it is live, since a job waiting on
    needs (the gate) has no check yet, and when it ended with no job listed (a
    startup_failure), as its own conclusion.
    """
    superseded = superseded_runs([(run["id"], run["workflow_id"]) for run in workflow_runs])
    kept = [
        row
        for row in raw
        if run_id_of(row.get("html_url")) not in superseded
        and not rerun_attempt_status(row, raw, workflow_runs)
    ]
    listed = {run_id_of(row.get("html_url")) for row in kept}
    as_itself = [
        {**run, "app": {"slug": "github-actions"}}
        for run in workflow_runs
        if run["id"] not in superseded and (run["status"] != "completed" or run["id"] not in listed)
    ]
    return normalize(kept + as_itself, gate)


def rerun_attempt_status(row: dict, raw: list[dict], workflow_runs: list[dict]) -> bool:
    """Return whether a commit status links to a job its live run has since replaced.

    A re-run keeps the run id and the old attempt's statuses but gives every job a new
    id, so a red one would read as the verdict of a job running again; that job's own
    check reports for it instead. A status from a job still listed is kept.
    """
    if (row.get("app") or {}).get("slug") != STATUS_APP:
        return False
    run_id = run_id_of(row.get("html_url"))
    if run_id not in {run["id"] for run in workflow_runs if run["status"] != "completed"}:
        return False
    current_jobs = {
        job_id_of(check.get("html_url"))
        for check in raw
        if (check.get("app") or {}).get("slug") != STATUS_APP
        and run_id_of(check.get("html_url")) == run_id
    }
    return job_id_of(row.get("html_url")) not in current_jobs


def status_checks(statuses: list[dict]) -> list[dict]:
    """Recast commit statuses in the check-run shape `normalize` reads.

    A `ci / <area> / <check>` status links to the job that ran the check, so
    its run and job ids come from the same URL a check run's would. A state
    with no check-run conclusion of the same name (`error`) normalises to error.
    """
    out: list[dict] = []
    for status in statuses:
        pending = status.get("state") == "pending"
        out.append(
            {
                "name": status.get("context", "?"),
                "status": "in_progress" if pending else "completed",
                "conclusion": None if pending else status.get("state"),
                "html_url": status.get("target_url"),
                "app": {"slug": STATUS_APP},
                "started_at": status.get("created_at"),
                "completed_at": status.get("updated_at"),
            }
        )
    return out


def required_contexts(repo: Repo, branch: str) -> frozenset[str]:
    rules = repo.github.get_list(repo.api(f"rules/branches/{branch}"))
    return frozenset(
        check["context"]
        for rule in rules
        if rule["type"] == "required_status_checks"
        for check in rule["parameters"]["required_status_checks"]
    )


def displayed_name(job_id: str, job: dict) -> str:
    """Return the check name a job reports under; a name that is only an expression reports as the job id."""
    name = job.get("name", job_id)
    return job_id if name.startswith("${{") else name


def workflows_running_jobs(names: set[str] | frozenset[str]) -> frozenset[str]:
    """Return the workflow files (repo-relative) that define a job displayed under one of names."""
    paths: set[str] = set()
    for path in sorted(WORKFLOWS_DIR.glob("*.y*ml")):
        jobs = (yaml.safe_load(path.read_text()) or {}).get("jobs") or {}
        if any(displayed_name(job_id, job) in names for job_id, job in jobs.items()):
            paths.add(path.relative_to(REPO_ROOT).as_posix())
    return frozenset(paths)


def runs_on_push_to(workflow: str, branch: str) -> bool:
    """Return whether a push to branch triggers workflow (repo-relative path)."""
    doc = yaml.safe_load((REPO_ROOT / workflow).read_text()) or {}
    triggers = doc.get(True, doc.get("on")) or {}  # YAML 1.1 reads the bare key `on` as True
    if isinstance(triggers, str | list):
        return "push" in triggers
    if "push" not in triggers:
        return False
    branches = (triggers["push"] or {}).get("branches")
    return branches is None or any(fnmatch(branch, pattern) for pattern in branches)


def fetch_merge_gate(
    repo: Repo, base: str, workflow_runs: list[dict], pushed: str | None = None
) -> MergeGate:
    """Read what merge waits for: the base's required checks and every job of their workflow runs.

    A required job such as quality-gate only appears once all its needs finish, so
    its run's lanes are what make --fail-fast fail fast. A stacked PR's base has
    no ruleset; it is gated by the trunk its stack lands on. A branch read with
    no PR (pushed) waits only for the required checks a push to it runs.
    """
    required = required_contexts(repo, base)
    if not required:
        trunk = repo.github.get(f"repos/{repo.slug}")
        required = required_contexts(repo, field_of(trunk, "default_branch", str))
    if pushed is not None:
        required = frozenset(
            name
            for name in required
            if any(runs_on_push_to(path, pushed) for path in workflows_running_jobs({name}))
        )
    gate_files = workflows_running_jobs(required)
    run_ids = frozenset(
        run["id"]
        for run in workflow_runs
        if run["path"] in gate_files
        or any(fnmatch(run["path"], glob) for glob in DEPLOY_WORKFLOW_GLOBS)
    )
    return MergeGate(required=required, run_ids=run_ids)


def normalize(runs: list[dict], gate: MergeGate) -> list[Check]:
    out: list[Check] = []
    for run in runs:
        completed = run.get("status") == "completed"
        conclusion = run.get("conclusion")
        if not completed or conclusion is None:
            status = "pending"
        else:
            status = CONCLUSION_MAP.get(conclusion, "error")
        url = run.get("html_url") or ""
        name = run.get("name", "?")
        run_id = run_id_of(url)
        out.append(
            Check(
                name=name,
                app=(run.get("app") or {}).get("slug", ""),
                status=status,
                url=run.get("html_url"),
                run_id=run_id,
                job_id=job_id_of(url),
                started_at=run.get("started_at"),
                completed_at=run.get("completed_at"),
                blocks_merge=gate.blocks(name, run_id),
            )
        )
    return sorted(
        out,
        key=lambda c: (
            {"failed": 0, "error": 0, "timeout": 0, "pending": 1}.get(c["status"], 2),
            c["name"].lower(),
        ),
    )


# ----------------------------------------------------------------------------- verdicts


def fetch_run_verdicts(repo: Repo, run_id: int) -> list[Verdict]:
    """Every `verdict-*` artifact on a run, unzipped and parsed.

    Artifacts are downloadable while the run is still in progress — unlike job
    logs, which only materialise once the whole run completes.
    """
    # A lane's verdict upload overwrites its artifact under a new id, so one listed
    # mid-run can be gone by the time it is read: list again and read its replacement.
    for _ in range(VERDICT_RELIST_ATTEMPTS):
        wanted = [
            a
            for a in run_artifacts(repo, run_id)
            if a.get("name", "").startswith(VERDICT_PREFIX) and not a.get("expired")
        ]
        with ThreadPoolExecutor(max_workers=MAX_PARALLEL_FETCHES) as pool:
            fetched = list(pool.map(lambda a: cached_artifact(repo, a["id"]), wanted))
        if all(blob is not None for blob in fetched):
            break
    else:
        raise CiRemoteError(f"run {run_id}'s verdict artifacts kept being replaced while read")
    blobs = [blob for blob in fetched if blob is not None]

    verdicts: list[Verdict] = []
    for artifact, blob in zip(wanted, blobs, strict=True):
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            for member in archive.namelist():
                if not member.endswith(".json"):
                    continue
                parsed: Verdict = json.loads(archive.read(member))
                parsed["artifact"] = artifact["name"]
                parsed["run_id"] = run_id
                parsed["created_at"] = artifact.get("created_at")
                verdicts.append(parsed)
    return verdicts


def run_artifacts(repo: Repo, run_id: int) -> list[dict]:
    """Return a run's artifacts; none for a run GitHub created too recently to list any."""
    try:
        doc = repo.github.get(repo.api(f"actions/runs/{run_id}/artifacts?per_page=100"))
    except GitHubError as err:
        if err.status == HTTPStatus.NOT_FOUND:
            return []
        raise
    return doc.get("artifacts", [])


def is_current_attempt(verdict: Verdict, checks: list[Check]) -> bool:
    """Return False for a verdict uploaded before the job that owns it last (re)started.

    A re-run keeps the run id and its artifacts, so the previous attempt's
    failing verdict sits beside a job that is running again. Artifacts carry no
    run_attempt; the owning job's started_at does. A verdict no check owns, or
    one with no upload time, cannot be proven stale and is kept.
    """
    same_run = [c for c in checks if c["run_id"] == verdict.get("run_id")]
    # A shard's artifact index names its one owner; a lane prefix can also claim a sibling shard.
    owners = [c for c in same_run if matches_by_matrix_index(verdict, c["name"])] or [
        c for c in same_run if verdict_matches(verdict, c["name"])
    ]
    uploaded = verdict.get("created_at")
    if not owners or not uploaded:
        return True
    return any(c["started_at"] is None or c["started_at"] <= uploaded for c in owners)


def cached_artifact(repo: Repo, artifact_id: int) -> bytes | None:
    if artifact_id not in repo.artifacts:
        blob = fetch_artifact(repo, artifact_id)
        if blob is None:
            return None
        repo.artifacts[artifact_id] = blob
    return repo.artifacts[artifact_id]


def fetch_artifact(repo: Repo, artifact_id: int) -> bytes | None:
    """Return an artifact's zip, or None when it is gone (HTTP 404)."""
    try:
        return repo.github.get_bytes(repo.api(f"actions/artifacts/{artifact_id}/zip"))
    except GitHubError as err:
        if err.status == HTTPStatus.NOT_FOUND:
            return None
        raise


def matrix_index(check_name: str) -> int | None:
    """0-based matrix position from a check's display name: "3/6" -> 2."""
    match = MATRIX_POSITION_RE.search(check_name)
    if not match:
        return None
    position, total = int(match.group(1)), int(match.group(2))
    return position - 1 if 1 <= position <= total else None


def artifact_index(artifact: str) -> tuple[str, int] | None:
    """Split `verdict-test-mutation-2` into ("test-mutation", 2)."""
    stem = artifact[len(VERDICT_PREFIX) :]
    match = ARTIFACT_INDEX_RE.search(stem)
    return (stem[: match.start()], int(match.group(1))) if match else None


def matches_by_matrix_index(verdict: Verdict, check_name: str) -> bool:
    """Handle a shard's artifact that carries no name its check name slugs to.

    `mutation (shard 3/6 (21 modules))` is matrix value 2, and its verdicts ride
    in `verdict-test-mutation-2` — so the per-module findings were stranded as
    "no matching check run" while the check itself fell back to a composite-step
    log tail. The index is the association. A shared word between the artifact
    stem and the check name keeps `verdict-anything-else-2` from claiming it.
    """
    index = matrix_index(check_name)
    parsed = artifact_index(verdict.get("artifact", ""))
    if index is None or parsed is None or parsed[1] != index:
        return False
    stem, _ = parsed
    return bool(set(slug(stem).split("-")) & set(slug(check_name).split("-")))


def verdict_matches(verdict: Verdict, check_name: str) -> bool:
    """Return True when a verdict belongs to a check because its lane or artifact name slugs to it.

    A check name carries decoration the artifact name cannot: matrix jobs render
    as `test-python (unit-a)` and sharded ones as `mutation (shard 3/6 (19
    modules))`, so a slug prefix counts — but only on a token boundary, or
    `verdict-lint` would claim `lint-python`.
    """
    target = slug(check_name)
    candidates = (
        slug(verdict.get("lane", "")),
        slug(verdict.get("artifact", "")[len(VERDICT_PREFIX) :]),
    )
    if any(c and (target == c or target.startswith(f"{c}-")) for c in candidates):
        return True
    return matches_by_matrix_index(verdict, check_name)


def explaining_verdicts(check: Check, verdicts: list[Verdict]) -> list[Verdict]:
    """Return the verdicts on this check that say why it is red.

    A `pass` verdict never explains a red check, and matching one is not
    hypothetical: the mutation shards write `mutation/shard-N` as `pass` before
    the job later fails, and that lane prefix-matches the failing check
    `mutation (shard N/6 (19 modules))`. Printing it put `FAIL … [pass]` in the
    failure section and suppressed the log tail that held the real reason.
    """
    return drop_content_free_rollups(matching_failing_verdicts(check, verdicts))


def matching_failing_verdicts(check: Check, verdicts: list[Verdict]) -> list[Verdict]:
    """Every failing verdict this check owns, rollups included.

    `explaining_verdicts` is what to PRINT; this is what the check accounts
    for. The difference matters to the orphan section: a rollup dropped as
    redundant has still been spoken for, and re-printing it as "no matching
    check run" puts the pointer-to-nothing back on screen.
    """
    return [
        v for v in verdicts if v.get("status") in VERDICT_BAD and verdict_matches(v, check["name"])
    ]


def drop_content_free_rollups(matched: list[Verdict]) -> list[Verdict]:
    """Within one artifact, a verdict with findings supersedes one without.

    A shard uploads both its per-module verdicts and a `mutation/shard-N`
    rollup whose whole summary is "its reason is only in this job's log" —
    which is false once a sibling verdict carries the file:line, and printing
    both buries the answer under a pointer to nothing.
    """
    informative = {v.get("artifact") for v in matched if v.get("findings")}
    return [v for v in matched if v.get("findings") or v.get("artifact") not in informative]


# ------------------------------------------------------------------- mutation shard records


def fetch_run_shards(repo: Repo, run_id: int) -> list[Shard]:
    """Every `mutation-log-*` artifact on a run, read for its per-module outcomes.

    The per-module verdicts say a module failed; only this artifact says
    whether that was a surviving mutant (a real test gap, with a line and a
    change to go read) or mutmut dying with nothing to show — two failures
    that need opposite reactions and read identically in a job log.
    """
    found = [
        a
        for a in run_artifacts(repo, run_id)
        if a.get("name", "").startswith(MUTATION_LOG_PREFIX) and not a.get("expired")
    ]
    # `gh run rerun --failed` uploads a SECOND `mutation-log-2` into the same
    # run, and run 35128539215 carried three generations of four shards — the
    # older ones with zero modules in them. Reading the first match printed the
    # empty one, so only the newest upload of each name counts.
    newest: dict[str, dict] = {}
    for artifact in sorted(found, key=lambda a: a.get("created_at", "")):
        newest[artifact["name"]] = artifact
    wanted = list(newest.values())
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_FETCHES) as pool:
        blobs = list(pool.map(lambda a: fetch_artifact(repo, a["id"]), wanted))
    shards: list[Shard] = []
    for artifact, blob in zip(wanted, blobs, strict=True):
        if blob is None:
            raise CiRemoteError(f"run {run_id}'s artifact {artifact['name']} is gone (HTTP 404)")
        shards.append(read_shard(artifact["name"], run_id, blob))
    return shards


def read_shard(name: str, run_id: int, blob: bytes) -> Shard:
    """Unzip one `mutation-log-N` artifact into its modules and its log's evidence."""
    modules: list[dict] = []
    log = ""
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        for member in archive.namelist():
            if member.endswith(SHARD_RECORD_MEMBER):
                modules = json.loads(archive.read(member)).get("modules", [])
            elif member.endswith(SHARD_LOG_MEMBER):
                log = archive.read(member).decode("utf-8", "replace")
    suffix = name[len(MUTATION_LOG_PREFIX) :]
    return Shard(
        artifact=name,
        run_id=run_id,
        index=int(suffix) if suffix.isdigit() else None,
        modules=modules,
        timeout_hits=len(PYTEST_TIMEOUT_RE.findall(log)),
        no_state=NO_STATE_MARK in log,
        sections={
            section_key(module, PART_LINE_RE.match(section)): SectionEvidence(
                timeout_hits=len(PYTEST_TIMEOUT_RE.findall(section)),
                # A section that also fails a test on its own is that test's, not the runner's.
                runner_fault=None
                if failures_beside_runner_fault(section)
                else runner_fault(section),
            )
            for module, section in split_shard_log(log)
        },
    )


def mutation_label(check_name: str) -> str | None:
    """Return the shard label of a `mutation (<label>)` check, or None for any other check."""
    match = MUTATION_CHECK_RE.match(check_name)
    return match.group("label") if match else None


def shard_for_check(check: Check, shards: list[Shard]) -> Shard | None:
    """Return the shard record belonging to a mutation check.

    `mutation (shard 3/6 (21 modules))` is matrix value 2 and uploads
    `mutation-log-2`. A one-module shard's row names only its module, so its
    record is the one whose sole module that is.
    """
    label = mutation_label(check["name"])
    if label is None:
        return None
    index = matrix_index(label)
    for shard in shards:
        if shard["run_id"] != check["run_id"]:
            continue
        if index is not None and shard["index"] == index:
            return shard
        if index is None and [m.get("module") for m in shard["modules"]] == [label]:
            return shard
    return None


def section_key(module: str, part: re.Match[str] | str | None) -> str:
    """Name a module part as the shard record and its log both can: the module, then (part N/M)."""
    label = part["part"] if isinstance(part, re.Match) else part
    return f"{module} (part {label})" if label else module


def module_line(module: dict, shard: Shard) -> str:
    """One module's outcome in the vocabulary a reader acts on.

    A survivor names the line and the change. An error names what actually
    happened instead — and when the log shows mutmut produced no state while
    tests were being killed at the per-mutant cap, that is an oversubscribed
    box and not a test weakness, so it says so and says it is safe to re-run.
    """
    name = section_key(module.get("module", "?"), module.get("part"))
    status = module.get("status", "?")
    # A log split by module reads each part's own section; an unmarked log, the shard's whole.
    evidence = shard["sections"].get(name) or SectionEvidence(
        timeout_hits=0 if shard["sections"] else shard["timeout_hits"], runner_fault=None
    )
    if status in MUTATION_WEAKNESS:
        survivors = module.get("survivors") or []
        if not survivors:
            lines = " ".join(str(line) for line in module.get("gap_lines") or [])
            return f"{name}  {status} — no test reaches line(s) {lines or '?'}"
        shown = [
            f"{s.get('file', name)}:{s.get('line', '?')} — {s.get('change', '?')}"
            for s in survivors
        ]
        return f"{name}  survivors: " + "; ".join(shown)
    if status == "error" and shard["no_state"] and evidence["timeout_hits"]:
        return (
            f"{name}  error — mutmut produced no state "
            f"({plural(evidence['timeout_hits'], 'test')} hit the per-test timeout); "
            "no survivors; safe to re-run"
        )
    if status == "error" and shard["no_state"] and (fault := evidence["runner_fault"]):
        return (
            f"{name}  error — mutmut produced no state: a runner fault "
            f"({fault}) broke the clean run, not a failing assertion; "
            "re-run once, and if it repeats the tests are leaking that resource"
        )
    if status == "error" and shard["no_state"]:
        return (
            f"{name}  error — mutmut produced no state and no test hit the per-test timeout, "
            "so the suite itself did not pass in the mutation workdir; a re-run will not help"
        )
    return f"{name}  {status} — {module.get('reason') or 'see shard.log'}"


def failing_modules(shard: Shard) -> list[dict]:
    return [m for m in shard["modules"] if m.get("status") not in ("pass", "skip")]


def is_timeout_only(shard: Shard) -> bool:
    """Say whether this shard's only failures are the box killing tests at the cap.

    Three things must hold, and the third is the one real data taught: mutmut
    produced no state, nothing survived, AND at least one test actually hit
    the per-test timeout. PR #1241's shards satisfied the first two with zero
    timeouts — their suite simply failed inside the mutation workdir, and
    re-running that spends half an hour to reach the same assertion error.
    """
    broken = failing_modules(shard)
    if not broken or not shard["no_state"] or not shard["timeout_hits"]:
        return False
    return all(m.get("status") not in MUTATION_WEAKNESS for m in broken)


# ----------------------------------------------------------------------------- job logs


def clean_log(raw: str) -> list[str]:
    """Strip the prefixes that make a raw Actions log unreadable.

    Removes ANSI, the per-line ISO timestamp (`gh api .../logs`) or the
    `job\tstep\ttimestamp` prefix (`gh run view --log`), grouping markers and
    blank lines; rewrites `##[error]` as `ERROR: ` so the failure reads as
    English.

    Per-test PASSED/SKIPPED progress lines go too: a `-vv` mutation shard
    prints hundreds of them, and they fill the whole window with tests that
    did not fail. FAILED and ERROR lines are kept.
    """
    lines: list[str] = []
    for raw_line in raw.splitlines():
        line = ANSI_RE.sub("", raw_line)
        line = RUNVIEW_PREFIX_RE.sub("", line)
        line = TS_PREFIX_RE.sub("", line).rstrip()
        if not line.strip() or NOISE_RE.match(line) or PYTEST_PASS_RE.search(line):
            continue
        lines.append(line.replace("##[error]", ERROR_MARK).replace("##[warning]", "WARNING: "))
    return lines


def failure_tail(lines: list[str], limit: int = FALLBACK_TAIL_LINES) -> list[str]:
    """Return the window ending at the last `ERROR:` line, not at the end of the log.

    A job log's literal tail is post-job cleanup: on a real mutation-shard
    failure the `##[error]` sat 51 lines from the end, so a plain tail showed
    artifact uploads and `git config` calls instead of the failure.
    """
    anchor: int | None = None
    for i, line in enumerate(lines):
        if line.startswith(ERROR_MARK):
            anchor = i
    if anchor is None:
        return lines[-limit:]
    return lines[max(0, anchor + 1 - limit) : anchor + 1]


def fetch_job_tail(repo: Repo, job_id: int) -> list[str]:
    endpoint = repo.api(f"actions/jobs/{job_id}/logs")
    try:
        blob = repo.github.get_bytes(endpoint)
    except GitHubError as err:
        if err.status == HTTPStatus.NOT_FOUND:
            return [f"(no log yet: GET {endpoint} -> 404; logs appear once the run completes)"]
        if err.status == HTTPStatus.GONE:
            return [f"(log gone: GET {endpoint} -> 410; GitHub no longer keeps it)"]
        raise
    return failure_tail(clean_log(blob.decode("utf-8", "replace")))


# ---------------------------------------------------------------------------- diagnosis


def diagnose(
    repo: Repo, checks: list[Check]
) -> tuple[list[Verdict], list[Shard], dict[str, list[str]], dict[str, str]]:
    """For every failing check: its verdict, its shard record, else its job-log tail.

    Returns (verdicts, shards, fallback tails by check name, source by check name).
    """
    covered = covered_steps(checks)
    failing = [c for c in checks if c["status"] in FAILING and c["name"] not in covered]
    # A running job uploads a red check's verdict the moment it fails, so its
    # run's artifacts are read too: the finding is on screen while the job,
    # and the run whose end releases its log, are still going.
    running = [c for c in checks if c["status"] == "pending" and c["app"] != STATUS_APP]
    run_ids = sorted({c["run_id"] for c in failing + running if c["run_id"] is not None})
    if not run_ids and not failing:
        return [], [], {}, {}

    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_FETCHES) as pool:
        batches = list(pool.map(lambda r: fetch_run_verdicts(repo, r), run_ids))
    verdicts = [v for batch in batches for v in batch if is_current_attempt(v, checks)]

    # Only a mutation job can own a shard record, so a PR whose red lanes are
    # all other jobs never pays for the listing.
    shard_runs = sorted({c["run_id"] for c in failing if mutation_label(c["name"]) is not None})
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_FETCHES) as pool:
        shard_batches = list(pool.map(lambda r: fetch_run_shards(repo, r or 0), shard_runs))
    shards = [s for batch in shard_batches for s in batch]

    # No run-level fallback: "some lane on this run failed" is not an answer to
    # "why is THIS check red". Pointing six mutation shards at lint-python's
    # verdict because they share a run is worse than saying nothing, so a check
    # with no verdict of its own goes to its log — including an aggregate job
    # like `quality-gate`, whose log tail is the lane table.
    sources: dict[str, str] = {}
    needs_log: list[Check] = []
    for check in failing:
        explaining = explaining_verdicts(check, verdicts)
        shard = shard_for_check(check, shards)
        if explaining:
            artifacts = sorted({v.get("artifact", "?") for v in explaining})
            sources[check["name"]] = f"verdict artifact {', '.join(artifacts)}"
        elif shard is not None and failing_modules(shard):
            sources[check["name"]] = f"shard record {shard['artifact']}"
        elif check["job_id"] is None:
            sources[check["name"]] = (
                f"external check ({check['app'] or 'unknown app'}) — open the URL"
            )
        else:
            needs_log.append(check)

    tails: dict[str, list[str]] = {}
    if needs_log:
        job_ids = [c["job_id"] for c in needs_log]
        with ThreadPoolExecutor(max_workers=MAX_PARALLEL_FETCHES) as pool:
            fetched = list(pool.map(lambda j: fetch_job_tail(repo, j or 0), job_ids))
        for check, tail in zip(needs_log, fetched, strict=True):
            tails[check["name"]] = tail
            sources[check["name"]] = (
                "no failing verdict in this run's artifacts — log tail"
                if check["run_id"] in {v.get("run_id") for v in verdicts}
                else "lane uploaded no verdict artifact — log tail"
            )
    return verdicts, shards, tails, sources


def red_steps_by_job(checks: list[Check]) -> dict[int, list[str]]:
    """Map each red job's id to the red `ci / <area> / <check>` statuses it posted.

    Such a status says which step broke; its job's verdict says why. Listing
    it under the job keeps one failure from being explained twice.
    """
    red_jobs = {
        c["job_id"]
        for c in checks
        if c["status"] in FAILING and c["app"] != STATUS_APP and c["job_id"] is not None
    }
    steps: dict[int, list[str]] = {}
    for check in checks:
        if (
            check["app"] == STATUS_APP
            and check["status"] in FAILING
            and check["job_id"] in red_jobs
        ):
            steps.setdefault(check["job_id"], []).append(check["name"])
    return steps


def covered_steps(checks: list[Check]) -> set[str]:
    """Every red step status that its red job already accounts for."""
    return {name for names in red_steps_by_job(checks).values() for name in names}


# -------------------------------------------------------------------------------- stack


def fetch_stack(repo: Repo) -> dict | None:
    """`gh stack view --json`, or None when the branch is not in a stack.

    Never `gh stack view` bare — without `--json` it opens a TUI that hangs
    under a PTY.
    """
    try:
        proc = subprocess.run(
            ["gh", "stack", "view", "--json"],
            capture_output=True,
            text=True,
            timeout=repo.timeout_s,
            check=False,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None
    if proc.returncode != 0:
        return None  # 2 = not in a stack; anything else = extension absent
    return json.loads(proc.stdout)


def fetch_stack_states(repo: Repo, numbers: list[int]) -> dict[int, dict]:
    """One GraphQL for every stack PR's merge state, threads, checks and reviews."""
    if not numbers:
        return {}
    aliases = " ".join(
        f"p{n}: pullRequest(number:{n}){{ number baseRefName headRefOid "
        "mergeable mergeStateStatus "
        "reviewThreads(first:100){nodes{isResolved}} "
        f"comments(last:{STACK_COMMENT_WINDOW}){{nodes{{author{{login}} body}}}} "
        "commits(last:1){nodes{commit{statusCheckRollup{contexts(first:100){nodes{"
        "__typename ... on CheckRun{name conclusion status "
        "checkSuite{workflowRun{databaseId workflow{databaseId}}}} "
        "... on StatusContext{context state targetUrl}"
        "}}}}}} }"
        for n in numbers
    )
    query = (
        f"query($owner:String!,$name:String!){{repository(owner:$owner,name:$name){{{aliases}}}}}"
    )
    data = repo.github.graphql(query, {"owner": repo.owner, "name": repo.name})
    repository = data["repository"] or {}
    return {pr["number"]: pr for pr in repository.values() if pr is not None}


def workflow_run_of(node: dict) -> tuple[int, int] | None:
    """Return a rollup check run's (run id, workflow id); None for a commit status or a non-Actions check."""
    run = (node.get("checkSuite") or {}).get("workflowRun")
    return (run["databaseId"], run["workflow"]["databaseId"]) if run else None


def rollup_contexts(pr_state: dict) -> list[tuple[str, str]]:
    """Return the PR's checks as (lane name, normalised status) pairs.

    One walk for both the counts and the failing names: deriving them twice
    from the same payload is how the two drift into disagreeing.
    """
    commits = (pr_state.get("commits") or {}).get("nodes") or []
    if not commits:
        return []
    rollup = commits[0]["commit"].get("statusCheckRollup") or {}
    nodes = (rollup.get("contexts") or {}).get("nodes", [])
    superseded = superseded_runs([run for run in map(workflow_run_of, nodes) if run])
    pairs: list[tuple[str, str]] = []
    for node in nodes:
        run = workflow_run_of(node)
        if (run[0] if run else run_id_of(node.get("targetUrl"))) in superseded:
            continue
        if node.get("__typename") == "CheckRun":
            name = node.get("name") or "?"
            raw = node.get("conclusion") if node.get("status") == "COMPLETED" else None
        else:
            name = node.get("context") or "?"
            raw = {"SUCCESS": "success", "FAILURE": "failure", "ERROR": "failure"}.get(
                node.get("state", "")
            )
        pairs.append(
            (name, CONCLUSION_MAP.get((raw or "").lower(), "pending") if raw else "pending")
        )
    return pairs


def rollup_counts(pairs: list[tuple[str, str]]) -> dict[str, int]:
    counts = empty_counts()
    for _, status in pairs:
        counts[status] += 1
    return counts


def parse_greptile(pr_state: dict) -> Greptile:
    """Read the newest Greptile review comment for its score and the commit it saw.

    Greptile re-reviews on each push but comments once, editing the body, so
    the score is only trustworthy next to the commit it names: a 4/5 against a
    sha two pushes old says nothing about the head.
    """
    blank = Greptile(score=None, out_of=None, commit=None, commit_url=None)
    nodes = (pr_state.get("comments") or {}).get("nodes") or []
    bodies = [
        n.get("body") or ""
        for n in nodes
        if "greptile" in ((n.get("author") or {}).get("login") or "").lower()
    ]
    if not bodies:
        return blank
    body = bodies[-1]
    score = GREPTILE_SCORE_RE.search(body)
    commit = GREPTILE_COMMIT_RE.search(body)
    return Greptile(
        score=int(score.group(1)) if score else None,
        out_of=int(score.group(2)) if score else None,
        commit=commit.group(2) if commit else None,
        commit_url=commit.group(1) if commit else None,
    )


def build_stack(repo: Repo, payload: dict) -> list[StackRow]:
    branches = payload.get("branches") or []
    trunk = payload.get("trunk") or TRUNK
    numbers = [b["pr"]["number"] for b in branches if b.get("pr")]
    states = fetch_stack_states(repo, numbers)
    rows: list[StackRow] = []
    for i, entry in enumerate(branches):
        expected = trunk if i == 0 else branches[i - 1]["name"]
        number = entry["pr"]["number"] if entry.get("pr") else None
        state = states.get(number) if number else None
        base = (state or {}).get("baseRefName")
        pairs = rollup_contexts(state) if state else []
        threads = ((state or {}).get("reviewThreads") or {}).get("nodes") or []
        rows.append(
            StackRow(
                branch=entry["name"],
                pr=number,
                head_sha=(state or {}).get("headRefOid"),
                base=base,
                expected_base=expected,
                is_current=bool(entry.get("isCurrent")),
                mergeable=(state or {}).get("mergeable"),
                merge_state_status=(state or {}).get("mergeStateStatus"),
                unresolved_threads=sum(1 for t in threads if not t["isResolved"]),
                counts=rollup_counts(pairs),
                failing_lanes=sorted(name for name, status in pairs if status in FAILING),
                greptile=parse_greptile(state)
                if state
                else Greptile(score=None, out_of=None, commit=None, commit_url=None),
                base_mismatch=bool(base and base != expected),
            )
        )
    return rows


# -------------------------------------------------------------------------- runner health


def runner_health() -> dict | None:
    """Ask the box what it is doing, when this IS the box. None everywhere else.

    A queued lane looks identical whether the host is thrashing or the GitHub
    pool is simply full, and the two have opposite fixes. Silent off the box:
    a laptop's load average says nothing about CI.
    """
    script = Path(__file__).resolve().parents[1] / "ci" / "runner.py"
    if not script.exists():
        return None
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "health"],
            capture_output=True,
            text=True,
            timeout=RUNNER_HEALTH_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        health = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    return health if health.get("is_runner_host") else None


def health_line(health: dict) -> str:
    """One line naming which of the two queueing causes this box is in."""
    threads = health["threads"] or 1
    load = health["loadavg"]["1m"]
    slots = health["cpu_slots"]
    listeners = health["listeners"]
    procs = health["processes"]
    if load > threads * OVERSUBSCRIBED_LOAD_RATIO:
        verdict = "BOX OVERSUBSCRIBED"
    elif listeners["online"] and not listeners["idle"]:
        verdict = "GITHUB POOL SATURATED — every listener is busy"
    else:
        verdict = "box has headroom"
    return (
        f"BOX: {verdict} | load {load}/{health['loadavg']['5m']}/{health['loadavg']['15m']} "
        f"on {threads} threads | cpu slots {slots['held']}/{slots['total']} held | "
        f"listeners {listeners['idle']} idle of {listeners['online']} online | "
        f"{procs['mutmut']} mutmut, {procs['pytest']} pytest"
    )


# ---------------------------------------------------------------------------- rendering


def header(report: dict) -> None:
    pr = report["pr"]
    counts = report["counts"]
    if pr:
        draft = "  [DRAFT]" if pr["is_draft"] else ""
        print(f"PR #{pr['number']} {pr['title']}{draft}")
        print(
            f"  base {pr['base']} | {pr['mergeable']} | "
            f"review: {pr['review_decision'] or 'none yet'} | "
            f"{plural(report['unresolved_thread_count'], 'unresolved thread')}"
        )
    else:
        print(f"Branch {report['head']['branch']} @ {report['head']['sha'][:9]} (no PR)")
    gates = sorted(
        (c for c in report["checks"] if c["name"] == GATE_CHECK),
        key=lambda c: c["started_at"] or "",
    )
    print(f"  gate: {GATE_CHECK} {gates[-1]['status'] if gates else 'not reported yet'}")
    failed = counts["failed"] + counts["error"] + counts["timeout"]
    print(
        f"  checks: {counts['passed']} pass / {failed} fail / "
        f"{counts['pending']} pending / {counts['skipped']} skipped"
        + ("  [TRUNCATED >600 checks]" if report["truncated"] else "")
    )


def clip(text: str, verbose: bool) -> str:
    if verbose or len(text) <= SHOWN_LINE_CHARS:
        return text
    return text[: SHOWN_LINE_CHARS - 1] + "…"


def render_verdict(verdict: Verdict, verbose: bool, pad: str = "  ") -> None:
    """Print a verdict's body: its summary, then every finding at file:line."""
    if verdict.get("summary"):
        print(f"{pad}{verdict['summary']}")
    for finding in verdict.get("findings", []):
        where = finding.get("file") or ""
        if where and finding.get("line"):
            where = f"{where}:{finding['line']}"
        message = clip(finding.get("message", ""), verbose)
        print(f"{pad}{where} — {message}" if where else f"{pad}{message}")
        detail = (finding.get("detail") or "").splitlines()
        if not detail:
            continue
        for detail_line in detail if verbose else detail[:DETAIL_PREVIEW_LINES]:
            print(f"{pad}    {clip(detail_line, verbose)}")
        if not verbose and len(detail) > DETAIL_PREVIEW_LINES:
            print(f"{pad}    … {len(detail) - DETAIL_PREVIEW_LINES} more lines (--verbose)")


def print_fail_line(check: Check, source: str) -> None:
    scope = "" if check["blocks_merge"] else "  [not required for merge]"
    print(f"FAIL  {check['name']}{scope}  [{check['status']}]  ({source})")


def render_log_tail(report: dict, check: Check, source: str, verbose: bool) -> None:
    print_fail_line(check, source)
    tail = report["fallback_tails"].get(check["name"], [])
    shown = tail if verbose else tail[-SHOWN_TAIL_LINES:]
    if len(tail) > len(shown):
        print(f"  … {len(tail) - len(shown)} earlier lines (--verbose)")
    for line in shown:
        print(f"  {line}")
    if not tail:
        print(f"  {check['url']}")


def render_shard(check: Check, shard: Shard, source: str) -> None:
    print_fail_line(check, source)
    for module in failing_modules(shard):
        print(f"  {module_line(module, shard)}")


def render_matched(check: Check, matched: list[Verdict], verbose: bool) -> None:
    """Print each verdict a check owns, under its lane when the lane is a sub-unit."""
    for verdict in matched:
        lane = verdict.get("lane", "?")
        if slug(lane) == slug(check["name"]):
            render_verdict(verdict, verbose, pad="  ")
        else:
            print(f"  {lane}  [{verdict.get('status', '?')}]")
            render_verdict(verdict, verbose, pad="    ")


def render_failing_check(report: dict, check: Check, verbose: bool) -> set[str]:
    """Render one red check. Returns the lane slugs it accounted for."""
    source = report["sources"].get(check["name"], "")
    matched = explaining_verdicts(check, report["verdicts"])
    shard = shard_for_check(check, report["shards"])
    if not matched and shard is not None and failing_modules(shard):
        render_shard(check, shard, source)
    elif not matched:
        render_log_tail(report, check, source, verbose)
    else:
        print_fail_line(check, source)
        render_matched(check, matched, verbose)
    steps = red_steps_by_job(report["checks"]).get(check["job_id"] or 0, [])
    if steps:
        print(f"  red steps: {', '.join(steps)}")
    if verbose and check["url"]:
        print(f"  source: {source} | {check['url']}")
    print()
    return {slug(v.get("lane", "")) for v in matching_failing_verdicts(check, report["verdicts"])}


def early_failures(report: dict) -> list[Check]:
    """Every still-running check that has already uploaded a failing verdict."""
    return [
        c
        for c in report["checks"]
        if c["status"] == "pending" and explaining_verdicts(c, report["verdicts"])
    ]


def render_failures(report: dict, verbose: bool) -> None:
    printed: set[str] = set()
    covered = covered_steps(report["checks"])
    for check in report["checks"]:
        if check["status"] in FAILING and check["name"] not in covered:
            printed |= render_failing_check(report, check, verbose)

    for check in early_failures(report):
        print(f"FAIL  {check['name']}  [still running — verdict uploaded the moment it failed]")
        render_matched(check, explaining_verdicts(check, report["verdicts"]), verbose)
        print()
        printed |= {
            slug(v.get("lane", "")) for v in matching_failing_verdicts(check, report["verdicts"])
        }

    for verdict in report["verdicts"]:
        if verdict.get("status") in VERDICT_BAD and slug(verdict.get("lane", "")) not in printed:
            print("(verdict with no matching check run — a lane failed inside a passing job)")
            print(f"FAIL  {verdict.get('lane', '?')}  [{verdict.get('status', '?')}]")
            render_verdict(verdict, verbose)
            print()


def render_pending(report: dict) -> None:
    early = {c["name"] for c in early_failures(report)}
    pending = [
        c["name"] for c in report["checks"] if c["status"] == "pending" and c["name"] not in early
    ]
    for name in pending:
        print(f"PEND  {name}")
    if pending:
        print()


def stack_greptile_text(row: StackRow) -> str:
    """Render the Greptile score next to the commit it read — the score alone can be stale."""
    greptile = row["greptile"]
    if greptile["score"] is None:
        return "greptile —"
    reviewed = greptile["commit"]
    if reviewed is None:
        mark = "@?"
    elif row["head_sha"] and reviewed.startswith(row["head_sha"][: len(reviewed)]):
        mark = f"@{reviewed[:9]}"
    else:
        mark = f"@{reviewed[:9]} STALE"
    return f"greptile {greptile['score']}/{greptile['out_of']} {mark}"


def render_stack(rows: list[StackRow], current_pr: int) -> None:
    if not rows:
        return
    print("STACK")
    width = max(len(r["branch"]) for r in rows)
    for row in rows:
        counts = row["counts"]
        marker = "*" if row["pr"] == current_pr else " "
        number = f"#{row['pr']}" if row["pr"] else "#----"
        head = (row["head_sha"] or "?")[:9]
        merge = f"{row['mergeable'] or '?'}/{row['merge_state_status'] or '?'}"
        state = (
            f"{head}  {merge}  {plural(row['unresolved_threads'], 'thread')}  "
            f"{counts['passed']} pass / {counts['failed'] + counts['error'] + counts['timeout']}"
            f" fail / {counts['pending']} pending  {stack_greptile_text(row)}"
            if row["pr"]
            else "no PR"
        )
        print(f" {marker} {number} {row['branch']:<{width}}  -> {row['base'] or '?'}  {state}")
        if row["failing_lanes"]:
            print(f"     failing: {', '.join(row['failing_lanes'])}")
        if row["base_mismatch"]:
            print(
                f"     WARNING: GitHub base is '{row['base']}' but the stack parent is "
                f"'{row['expected_base']}' — every diff-scoped gate (mutation, test-impact, "
                "diff-cover) is scoped against the wrong branch."
            )
    print()


def lane_advice(report: dict) -> list[str]:
    """Collect what the lanes said to do, plus the stack's own retargets."""
    failing = [v for v in report["verdicts"] if v.get("status") in VERDICT_BAD]
    advice = [line for v in drop_content_free_rollups(failing) for line in v.get("advice", [])]
    advice += [
        f"Retarget #{row['pr']} onto '{row['expected_base']}': "
        f"`gh pr edit {row['pr']} --base {row['expected_base']}`."
        for row in report["stack"]
        if row["base_mismatch"]
    ]
    return advice


def pr_ready_to_merge(report: dict) -> bool:
    """Whether a PR's required checks passed and nothing blocks its merge, whatever else still runs."""
    return report["pr"] is not None and report["gate_passed"] and not report["merge_blocked"]


def state_advice(report: dict, branch: str) -> list[str]:
    """Collect what the PR's state says to do: conflicts, threads, reruns, reviews."""
    advice: list[str] = []
    pr = report["pr"] or {}
    counts = report["counts"]
    if pr.get("mergeable") == "CONFLICTING":
        advice.append(f"Merge conflicts with '{pr['base']}' — `git merge origin/{pr['base']}`.")
        if pr["base"] != TRUNK:
            advice.append(
                f"A stacked PR is also checked against {TRUNK}: if the head already contains "
                f"'{pr['base']}', merge origin/{TRUNK} into the stack's bottom branch and up."
            )
    if report["unresolved_thread_count"]:
        advice.append(
            f"{plural(report['unresolved_thread_count'], 'unresolved review thread')}: "
            f"`mise pr:comments {branch}`."
        )
    if report["blocking_red"] and counts["pending"]:
        # ci:watch would stop on the same red check at once; the rest are worth one wait.
        advice.append(
            f"{plural(counts['pending'], 'check')} still running behind the failure: "
            f"`mise ci:remote --watch {branch}` waits for all of them, so one push fixes every red lane."
        )
    elif report["deferred"] is not None:
        advice.append(
            f"CI is deferred ({report['deferred']}): no lane ran and quality-gate stays "
            "unreported. It re-runs in full by itself once the PR stacked on it closes, is "
            "retargeted or drops it, or its parent merges or is queued. A push runs it now only "
            "if the PR stacked on it does not contain the new head."
        )
    elif counts["pending"] and not pr_ready_to_merge(report):
        advice.append(
            f"{plural(counts['pending'], 'check')} still running: `mise ci:watch {branch}`."
        )
    elif report["unreported_required"] and not report["blocking_red"]:
        advice.append(
            f"Required {', '.join(report['unreported_required'])} not reported yet: "
            f"`mise ci:watch {branch}`."
        )
    if any(is_timeout_only(s) for s in report["shards"]):
        advice.append(
            "A mutation shard failed with no survivors — mutmut produced no state while tests "
            "were being killed at the per-mutant cap. `mise ci:remote --rerun-timeouts` re-runs "
            "the failed jobs."
        )
    red = [c["name"] for c in report["checks"] if c["status"] in FAILING]
    if red and not any(v.get("status") in VERDICT_BAD for v in report["verdicts"]):
        advice.append(
            f"{plural(len(red), 'lane')} failed with no verdict artifact — the tails above are "
            "all GitHub has. Give the lane a verdict (.github/actions/upload-verdict) "
            "so the next reader gets file:line."
        )
    if pr.get("review_decision") == "CHANGES_REQUESTED":
        advice.append("A reviewer requested changes — address them, then re-request review.")
    return advice


def collect_advice(report: dict, branch: str) -> list[str]:
    """Every next step, in order, with the repeats dropped.

    Two lanes can carry the same advice line — the mutation shards all point
    at `mise mutation:replay` — and printing it once per shard buries the
    others.
    """
    deduped: list[str] = []
    for line in lane_advice(report) + state_advice(report, branch):
        if line not in deduped:
            deduped.append(line)
    return deduped


def render(report: dict, verbose: bool) -> None:
    header(report)
    if report["runner_health"]:
        print(f"  {health_line(report['runner_health'])}")
    print()
    render_failures(report, verbose)
    render_pending(report)
    render_stack(report["stack"], (report["pr"] or {}).get("number", 0))
    if report["advice"]:
        print("ADVICE")
        for line in report["advice"]:
            print(f"  - {line}")
    else:
        print("ADVICE\n  - Nothing blocking on GitHub's side. Merge per team policy.")

    if verbose:
        print("\nPASSING")
        for check in report["checks"]:
            if check["status"] not in FAILING and check["status"] != "pending":
                print(f"  {check['status']:<8}{check['name']}")


# ------------------------------------------------------------------------------- driver


def stack_snapshot(repo: Repo) -> tuple[dict, int]:
    """Fetch the whole stack and nothing else — one row per PR, no per-check diagnosis.

    Red when any PR carries a failing check or targets the wrong base: the
    question `--stack` answers is "which PR in this stack do I go fix", and a
    zero exit has to mean none of them.
    """
    t0 = time.monotonic()
    payload = fetch_stack(repo)
    rows = build_stack(repo, payload) if payload else []
    red = any(
        row["base_mismatch"]
        or row["counts"]["failed"] + row["counts"]["error"] + row["counts"]["timeout"]
        for row in rows
    )
    report = {
        "schema_version": SCHEMA_VERSION,
        "repo": repo.slug,
        "stack": rows,
        "fetched_at": datetime.now(UTC).isoformat(),
        "durationMs": int((time.monotonic() - t0) * 1000),
    }
    return report, (1 if red else 0)


def render_stack_only(report: dict) -> None:
    rows: list[StackRow] = report["stack"]
    if not rows:
        print(
            "ci:remote --stack: this branch is not in a gh stack "
            "(or the `gh stack` extension is not installed)."
        )
        return
    current = next((row["pr"] for row in rows if row["is_current"]), 0)
    render_stack(rows, current or 0)


def snapshot_once(repo: Repo, target: Target, with_stack: bool) -> tuple[dict, int]:
    t0 = time.monotonic()
    pr_meta = None if target.pr_number is None else fetch_pr_state(repo, target.pr_number)
    head = (
        pr_meta["headRefOid"] if pr_meta else target.sha or fetch_branch_head(repo, target.branch)
    )
    if head is None:
        raise CiRemoteError(
            f"no PR and no branch '{target.branch}' on {repo.slug} — push first or check the name"
        )
    # Runs first: a run already completed here has every job's check in the reads below.
    workflow_runs, workflows_truncated = fetch_pages(
        repo, "actions/runs", "workflow_runs", f"head_sha={head}&"
    )
    # Statuses before checks: a job posts one only once started, so its check is in the later read.
    statuses, statuses_truncated = fetch_pages(repo, f"commits/{head}/status", "statuses")
    runs, runs_truncated = fetch_pages(repo, f"commits/{head}/check-runs", "check_runs")
    if pr_meta:
        gate = fetch_merge_gate(repo, pr_meta["baseRefName"], workflow_runs)
    else:
        gate = fetch_merge_gate(repo, target.branch, workflow_runs, pushed=target.branch)
    checks = live_checks(runs + status_checks(statuses), workflow_runs, gate)
    truncated = runs_truncated or statuses_truncated or workflows_truncated
    counts = {k: sum(1 for c in checks if c["status"] == k) for k in COUNT_KEYS}
    verdicts, shards, tails, sources = diagnose(repo, checks)

    stack_payload = fetch_stack(repo) if with_stack else None
    stack_rows = build_stack(repo, stack_payload) if stack_payload else []

    threads = pr_meta["reviewThreads"] if pr_meta else {"nodes": [], "totalCount": 0}
    unresolved = sum(1 for t in threads["nodes"] if not t["isResolved"])
    thread_total = threads["totalCount"]
    report = {
        "schema_version": SCHEMA_VERSION,
        "repo": repo.slug,
        "pr": {
            "number": target.pr_number,
            "title": pr_meta["title"],
            "url": pr_meta["url"],
            "head_sha": pr_meta["headRefOid"],
            "base": pr_meta["baseRefName"],
            "head": pr_meta["headRefName"],
            "mergeable": pr_meta["mergeable"],
            "review_decision": pr_meta["reviewDecision"],
            "is_draft": bool(pr_meta["isDraft"]),
        }
        if pr_meta
        else None,
        "head": {"branch": pr_meta["headRefName"] if pr_meta else target.branch, "sha": head},
        "checks": checks,
        "verdicts": verdicts,
        "shards": shards,
        "fallback_tails": tails,
        "sources": sources,
        "stack": stack_rows,
        "runner_health": runner_health(),
        "unresolved_thread_count": unresolved,
        "thread_count_total": thread_total,
        "threads_truncated": thread_total > 100,
        "counts": counts,
        "truncated": truncated,
        "fetched_at": datetime.now(UTC).isoformat(),
        "durationMs": int((time.monotonic() - t0) * 1000),
    }
    report["early_failures"] = [c["name"] for c in early_failures(report)]
    report["blocking_red"] = [
        c["name"]
        for c in checks
        if c["blocks_merge"] and (c["status"] in FAILING or c["name"] in report["early_failures"])
    ]
    # quality-gate is only created once every lane it needs has finished, so a
    # head whose lanes are all done can still be waiting on it.
    report["unreported_required"] = sorted(gate.required - {c["name"] for c in checks})
    report["gate_runs"] = len(gate.run_ids)
    # A stacked PR its child covers, with nothing else running: no gate reports until
    # it is the top or merges next.
    deferral = [
        str(s.get("description") or "")
        for s in statuses
        if s.get("context") == STACK_STATUS_CONTEXT and s.get("state") == "pending"
    ]
    # Read from the live checks: a superseded run's deferral says nothing about its successor.
    live_deferral = any(
        c["name"] == STACK_STATUS_CONTEXT and c["status"] == "pending" for c in checks
    )
    # A marker the full run failed to clear is stale once its required gate reported.
    report["deferred"] = (
        deferral[0]
        if deferral and live_deferral and counts["pending"] == 1 and report["unreported_required"]
        else None
    )
    # On a push past its gate, what still runs is the deploy, rollback included.
    report["gate_passed"] = (
        bool(gate.required)
        and not report["unreported_required"]
        and all(c["status"] == "passed" for c in checks if c["name"] in gate.required)
    )
    conflicting = bool(pr_meta) and pr_meta["mergeable"] == "CONFLICTING"
    report["merge_blocked"] = (
        conflicting or bool(report["blocking_red"]) or report["deferred"] is not None
    )
    report["advice"] = collect_advice(report, target.branch)
    return report, (1 if report["merge_blocked"] else 0)


COMPACT_TAIL_LINES = 12


def compact_report(report: dict) -> dict:
    """Return only what a reader must act on: red lanes, their verdicts, their modules.

    This is what mise ci:status prints. The full JSON report also carries passing
    checks, every lane's sources, the stack and the whole log-tail window.
    """
    red = [c for c in report["checks"] if c["status"] in FAILING]
    explained = red + early_failures(report)
    # A verdict a check claims is that check's to show (rollups dropped); only
    # the unclaimed failures are added, as render_failures prints them.
    claimed = {id(v) for c in explained for v in matching_failing_verdicts(c, report["verdicts"])}
    orphans = [
        v for v in report["verdicts"] if v.get("status") in VERDICT_BAD and id(v) not in claimed
    ]
    verdicts: list[dict] = []
    seen: set[tuple[str, str]] = set()
    candidates = [v for c in explained for v in explaining_verdicts(c, report["verdicts"])]
    for verdict in candidates + orphans:
        key = (str(verdict.get("lane")), str(verdict.get("artifact")))
        if key not in seen:
            seen.add(key)
            verdicts.append(verdict)
    shards = []
    for check in red:
        shard = shard_for_check(check, report["shards"])
        if shard is not None:
            shards.append({**shard, "modules": failing_modules(shard)})
    names = {check["name"] for check in red}
    tails = {
        name: report["fallback_tails"][name][-COMPACT_TAIL_LINES:]
        for name in names
        if name in report["fallback_tails"]
    }
    return {
        "schema_version": report["schema_version"],
        "repo": report["repo"],
        "pr": report["pr"],
        "head": report["head"],
        "counts": report["counts"],
        "unresolved_thread_count": report["unresolved_thread_count"],
        "failed": [
            {
                "name": check["name"],
                "status": check["status"],
                "url": check["url"],
                "blocks_merge": check["blocks_merge"],
            }
            for check in red
        ],
        "early_failures": report["early_failures"],
        "unreported_required": report["unreported_required"],
        "deferred": report["deferred"],
        "verdicts": verdicts,
        "shards": shards,
        "fallback_tails": tails,
        "advice": report["advice"],
        "truncated": report["truncated"],
    }


def rerun_timeouts(repo: Repo, report: dict) -> int:
    """Re-run the failed jobs of a run whose only mutation failures are timeouts.

    Refuses on anything else. A surviving mutant is a red lane a re-run will
    not turn green, and asking the box to prove that again costs half an hour.
    """
    failing = [c for c in report["checks"] if c["status"] in FAILING]
    if not failing:
        print("--rerun-timeouts: nothing is failing on this PR — nothing to re-run.")
        return 0

    runs: set[int] = set()
    blockers: list[str] = []
    for check in failing:
        shard = shard_for_check(check, report["shards"])
        if shard is not None and is_timeout_only(shard) and check["run_id"] is not None:
            runs.add(check["run_id"])
        else:
            blockers.append(check["name"])
    if blockers:
        print("--rerun-timeouts: refusing. These failures are not per-test timeouts, so a")
        print("re-run would spend the box to reach the same answer:")
        for name in blockers:
            print(f"  - {name}")
        return 1

    for run_id in sorted(runs):
        repo.github.post(repo.api(f"actions/runs/{run_id}/rerun-failed-jobs"))
        print(f"--rerun-timeouts: re-ran the failed jobs of run {run_id}.")
    print(f"--rerun-timeouts: {plural(len(runs), 'run')} re-queued. `--watch` to follow them.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Why this PR is red, in one command.")
    parser.add_argument(
        "branch", nargs="?", default=None, help="branch or PR number (default: current branch)"
    )
    parser.add_argument("--json", action="store_true", help="emit only the JSON report")
    parser.add_argument(
        "--compact",
        action="store_true",
        help="with --json, keep only red lanes, their findings and the last log lines",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="full finding details + passing lanes"
    )
    parser.add_argument("--watch", action="store_true", help="poll until checks are terminal")
    parser.add_argument(
        "--fail-fast",
        action="store_true",
        help="with --watch, stop at the first failed check and print its failure",
    )
    parser.add_argument("--no-stack", action="store_true", help="skip the gh stack section")
    parser.add_argument(
        "--stack",
        action="store_true",
        help="the gh stack alone: one line per PR, no per-check diagnosis",
    )
    parser.add_argument(
        "--rerun-timeouts",
        action="store_true",
        help="re-run the failed jobs when every failure is a mutation per-test timeout",
    )
    parser.add_argument(
        "--interval",
        default=os.environ.get("GAIA_CI_INTERVAL", "30"),
        help="seconds between polls in --watch (default 30)",
    )
    parser.add_argument(
        "--max-wait",
        default=os.environ.get("GAIA_CI_MAX_WAIT", "1800"),
        help="max total seconds to poll in --watch (default 1800)",
    )
    parser.add_argument(
        "--timeout",
        default=os.environ.get("GAIA_PR_TIMEOUT", "45"),
        help="per-network-call timeout seconds (default 45)",
    )
    return parser


def parse_options(args: argparse.Namespace) -> Options:
    """Validate the three duration flags together; exit 2 on any bad one."""
    durations = {
        "--timeout": args.timeout,
        "--interval": args.interval,
        "--max-wait": args.max_wait,
    }
    parsed: dict[str, int] = {}
    for label, raw in durations.items():
        try:
            parsed[label] = int(raw)
        except ValueError:
            eprint(f"usage error: {label} must be an integer, got {raw!r}")
            sys.exit(2)
        if parsed[label] <= 0:
            eprint(f"usage error: {label} must be >= 1")
            sys.exit(2)
    if args.fail_fast and not args.watch:
        eprint("usage error: --fail-fast only applies to --watch")
        sys.exit(2)
    if args.compact and not args.json:
        eprint("usage error: --compact only applies to --json")
        sys.exit(2)
    if args.stack and (args.no_stack or args.watch or args.rerun_timeouts or args.compact):
        eprint("usage error: --stack is its own mode — it takes no other mode flag")
        sys.exit(2)
    return Options(
        as_json=args.json,
        compact=args.compact,
        verbose=args.verbose,
        watch=args.watch,
        fail_fast=args.fail_fast,
        with_stack=not args.no_stack,
        stack_only=args.stack,
        rerun_timeouts=args.rerun_timeouts,
        interval=parsed["--interval"],
        max_wait=parsed["--max-wait"],
        timeout_s=parsed["--timeout"],
    )


def print_poll(report: dict, poll: int, elapsed: int, max_wait: int) -> None:
    counts = report["counts"]
    early = len(report["early_failures"])
    red = counts["failed"] + counts["error"] + counts["timeout"] + early
    running_red = f" ({early} still running)" if early else ""
    print(
        f"watch[{poll}] {datetime.now(UTC).strftime('%H:%M:%S')}: "
        f"{red} failed{running_red}, {counts['pending'] - early} pending "
        f"(elapsed {elapsed}s / max {max_wait}s)"
    )


def stops_fast(report: dict, options: Options, announced: bool) -> tuple[bool, bool]:
    """Return whether --fail-fast stops on this poll, and whether the deploy wait was announced.

    A red job of a push past its gate is the deploy's, and its rollback runs after
    it in the same run, so the watch waits for that run instead of stopping before
    prod is known.
    """
    if report["deferred"] is not None:
        # Nothing runs until the stack moves: waiting out the budget would only hide that.
        if not options.as_json:
            print(f"watch: CI on this PR is deferred — {report['deferred']}.")
        return True, announced
    if not report["merge_blocked"]:
        return False, announced
    if report["pr"] is not None or not report["gate_passed"]:
        if options.fail_fast and not options.as_json:
            print("watch: stopping at the first failure that blocks merge (--fail-fast).")
        return options.fail_fast, announced
    if not announced and not options.as_json:
        print(
            "watch: the gate passed, so this is the deploy failing — waiting for its "
            "run to finish, rollback included."
        )
    return False, True


def watch(repo: Repo, target: Target, options: Options) -> tuple[dict, int]:
    """Poll until no check is pending, the budget runs out, or (fail-fast) merge is blocked."""
    deadline = time.monotonic() + options.max_wait
    poll = 0
    announced = False
    while True:
        poll += 1
        try:
            report, exit_code = snapshot_once(repo, target, options.with_stack)
        except GitHubError as err:
            if not err.transient or time.monotonic() + options.interval > deadline:
                raise
            eprint(f"watch[{poll}] {datetime.now(UTC).strftime('%H:%M:%S')}: skipped — {err}")
            time.sleep(options.interval)
            continue
        if target.pr_number is None:
            target = replace(target, sha=report["head"]["sha"])
        pending = report["counts"]["pending"]
        if not options.as_json:
            elapsed = int(time.monotonic() - (deadline - options.max_wait))
            print_poll(report, poll, elapsed, options.max_wait)
        stop, announced = stops_fast(report, options, announced)
        if stop:
            break
        # A required check that has not reported is a run still starting or a gate not yet created.
        unreported = report["unreported_required"]
        # A PR is mergeable once its required checks passed; a leftover pending check merge
        # does not wait for (a queued job on a removed runner label) must not hold the watch.
        # A push's gate passing is not the end: the deploy still runs after it.
        settled = pr_ready_to_merge(report) or (
            pending == 0 and bool(report["checks"]) and not unreported
        )
        if settled or time.monotonic() + options.interval > deadline:
            if not settled:
                # Out of time is not green: the run is pending, stalled or never started.
                exit_code = 1
                if not options.as_json:
                    missing = f" ({', '.join(unreported)} never reported)" if unreported else ""
                    print(
                        f"watch: stopped after {options.max_wait}s with {pending} still pending"
                        f"{missing}."
                    )
            break
        time.sleep(options.interval)
    if not options.as_json:
        print()
    return report, exit_code


def terminated(signum: int, _frame: FrameType | None) -> None:
    raise CiRemoteError(
        f"terminated by {signal.Signals(signum).name} before the read finished (an outer timeout?)",
        code=128 + signum,
    )


def main() -> int:
    args = build_parser().parse_args()
    options = parse_options(args)
    owner, name = parse_repo()
    signal.signal(signal.SIGTERM, terminated)
    try:
        github = replace(GitHub.from_env(), timeout=float(options.timeout_s))
        return run(Repo(owner, name, options.timeout_s, github), args.branch, options)
    except (GitHubError, CiRemoteError) as err:
        code = exit_code(err) if isinstance(err, GitHubError) else err.code
        eprint(f"ci:remote: {err}")
        if options.as_json:
            # A reader that discards stderr (ci:status under a timeout) still learns why.
            failure = {"schema_version": SCHEMA_VERSION, "error": str(err), "exit_code": code}
            print(json.dumps(failure, indent=2))
        return code


def run(repo: Repo, branch_arg: str | None, options: Options) -> int:
    if options.stack_only:
        report, exit_code = stack_snapshot(repo)
        if options.as_json:
            print(json.dumps(report, indent=2))
        else:
            render_stack_only(report)
        return exit_code

    branch = branch_arg or current_branch()
    target = resolve_target(repo, branch)

    if options.watch:
        report, exit_code = watch(repo, target, options)
    else:
        report, exit_code = snapshot_once(repo, target, options.with_stack)

    if options.rerun_timeouts:
        return rerun_timeouts(repo, report)
    if options.as_json:
        print(json.dumps(compact_report(report) if options.compact else report, indent=2))
    else:
        render(report, options.verbose)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
