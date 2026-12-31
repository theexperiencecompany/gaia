#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["defusedxml==0.7.1"]
# ///
"""verdict.py — turning what a run produced into a verdict a reader can act on.

Every subcommand here takes raw output from something else — a diff, a JUnit
report, a linter's stdout, a job's step outcomes — and answers one question
about it, loudly, with the exact reason on failure.

`emit` is the ONLY producer of the verdict contract, and every gated lane goes
through it, because the three things a reader needs were three things a lane
could forget separately: the inline `::error file=,line=` annotation, the
step-summary block, and a machine-readable file an agent can read without
scrolling a 190k-line log. Written from one call they cannot drift apart.
`consolidate` is the other half: the gate reads every lane's file, and a lane
that reported NOTHING is a failure too — silence is how a lane stops running
without anybody noticing.

Subcommands:
    emit --lane L (--status S --summary "…" | --job-status <job.status>)
         [--finding f:l:msg [--detail-file p]]… [--advice "…"]…
         [--out DIR] [--only-if-missing]
        Write <out>/<lane>.json, annotate, summarise, and print the one-line
        human verdict. Always exits 0: it reports, it does not decide
        (`ci_verdict_die` in lib/log.sh is the dying call site). `--job-status`
        is what the upload-verdict composite passes for a lane that wrote no
        verdict of its own — see JOB_STATUS_VERDICT.
    dir
        Print the directory `emit` writes to, by the same resolution:
        $GAIA_VERDICT_DIR, else $RUNNER_TEMP/verdicts, else the checkout's
        verify-logs/verdicts. For scripts that need the path — read it, never
        re-derive it.
    check-ownership --family F [--out DIR]
        Exit 1 naming any verdict in the directory whose lane this job does not
        own, so a stray file is a red line pointing at itself rather than a
        phantom lane in the gate's table.
    consolidate DIR --expect "job[@family][*planned-members][=job-result],…"
        The gate's verdict. Print the table every lane's JSON forms and exit 1
        if any lane failed, timed out, errored — or never reported at all.
    pytest-verdict <junit.xml> --lane L --exit-code N [--path-prefix P] [--out DIR]
                   [--retried <retry junit.xml> --run-id N]
        Turn a pytest JUnit report into a verdict: one finding per failed test,
        at its own file and line, with the assertion tail as the detail. With
        --retried, it passes only when the merge queue's retry passed every
        failure, and names each one RETRIED with the run.
    regression-proof-scope --services true|false <file> ...
        Print the changed test files one tier proves: false keeps those only
        service-free slices own (lint-python, every push), true the rest (the
        integration slice, in the queue). Driven by `pytest.sh regression-proof`.
    regression-proof-select <pr_file> <base_file> [<pr_file> <base_file> ...]
        Print one pytest node id per line for every `@pytest.mark.regression`
        test the PR ADDS. Driven by `pytest.sh regression-proof`.
    regression-proof-base-support --head-repo DIR --base-repo DIR <test file> ...
        Print the PR's test files the base's own version stands in for when these are proved
        on base: the support that needs product code the PR adds (lib/base_imports.py). Driven
        by `pytest.sh regression-proof`.
    regression-proof-importable <junit.xml> <node id> ...
        Print the node ids whose test module that collect-only run could import.
    regression-proof-verdict [<junit.xml> ...] [--run <junit.xml> <log> ...]
                             [--base-root DIR] [--head-repo DIR] [--base-repo DIR] [--lane L] [--path-prefix P] [--out DIR]
        Decide whether the base-revision run actually proved anything: every
        regression test must have FAILED — not passed, not skipped, not
        merely errored, and not left uncollectable by a conftest or module
        that cannot import on base (named at its file and first error line).
    check [--lane L] [--fallback F] [--path-prefix P] -- <command...>
        A check step's shell: run the command, stream its output, and when it
        fails write `<job>/<step id>`'s verdict from what it printed (every
        file:line it names, else its first error lines) and flag the job's next
        upload step. Exits with the command's code.
    sarif <report.sarif> --lane L [--out DIR]
        Write a failed scanner step's verdict (gitleaks, semgrep) from its SARIF
        report: one finding per result, at its location.
    post-statuses --job J --results FILE --job-tasks JSON [--step check=outcome ...]
                  [--reused JSON] [--check C]
                  [--no-post | --repo R --sha S --run-id N --job-id J]
        Post one `ci / <area> / <check>` commit status per check of job J (its
        nx targets' metadata.ci), from run-job's task results and the outcome
        of each check a step ran, and fail when any check failed. With --check,
        post just that finished check (run-job calls it as each one ends); the
        job's post then skips it.
    reuse-plan --repo R --workflow W --branch B --base B --head-sha S --run-id N --event E
        Write `reused`: the checks whose last pass on this PR still holds.
    passed-jobs --repo R --workflow W --branch B --base B --run-id N
        On a manual run: the jobs this branch's earlier manual runs passed and
        nothing changed since. detect does not start them again.
    queue-verified --repo R --workflow W --sha S
        Write `queue_run` / `queue_run_url`: the green merge_group run that
        already checked S, or empty (full tier), including when the API fails.
    flaky-tests <pytest output> --out FILE
        Write the tests that failed and then passed on the flake gate's rerun,
        each with its first attempt's traceback, as JSON. Driven by
        `pytest.sh flake-gate`.
    flaky-issues <FILE> --repo R --run-url U
        Keep one `flaky: <nodeid>` issue per test in FILE: create it, or update
        its last-seen run and count and reopen it. Always exits 0: a GitHub
        failure is a warning, never a red job.

Interpreters: the JUnit readers need defusedxml and are invoked with
`uv run --no-project` (the PEP 723 block above is what supplies it); the rest
are stdlib-only and run under a plain `python3` / the suite's venv. That is why
defusedxml is imported inside the subcommands that need it rather than at
module level — a top-level import would break every plain-`python3` call.
"""

from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from enum import StrEnum
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import NamedTuple, TypedDict, cast
import urllib.parse
import zipfile

from lib import nx_affected, output_findings, test_slices
from lib.base_imports import TESTS, Imports, Tree
from lib.github import (
    STATUS_DESCRIPTION_LIMIT,
    GitHub,
    GitHubError,
    Json,
    field_of,
    ran_from,
    records,
    text_of,
)
from lib.output_findings import Finding, FlakyTest

REPO_ROOT = Path(__file__).resolve().parents[2]
# Where verdicts go, most specific first. The checkout is LAST on purpose: a
# self-hosted workspace persists between jobs (`clean:` is false there), so a
# previous job's verdicts sit in the tree waiting to be uploaded by the next
# one — stale lanes from another PR reaching a gate. And anything else running
# in the job that writes there pollutes the lane's verdict: run 34586506166's
# gate table carried `mutation/app/does_not_exist.py`, a fixture from an
# end-to-end TEST that `test-harness-tools` had just run, reported as a lane.
# RUNNER_TEMP is per-job and GitHub wipes it, so it is right by construction on
# a runner; `verify-logs/verdicts` stays the answer on a dev machine.
VERDICT_DIR_ENV = "GAIA_VERDICT_DIR"
CHECKOUT_VERDICT_DIR = REPO_ROOT / "verify-logs" / "verdicts"
FLAKY_LABEL = "flaky-test"
FLAKY_TITLE_PREFIX = "flaky: "
FLAKY_TITLE_CHARS = 256  # GitHub's issue title limit
FLAKY_TRACEBACK_CHARS = 4000
FLAKY_ISSUES_PER_PAGE = 100
FLAKY_OCCURRENCES = re.compile(r"^- Occurrences: (?P<count>\d+)$", re.MULTILINE)


def default_out_dir() -> Path:
    """Return the verdict directory when no `--out` says otherwise."""
    override = os.environ.get(VERDICT_DIR_ENV)
    if override:
        return Path(override)
    runner_temp = os.environ.get("RUNNER_TEMP")
    if runner_temp:
        return Path(runner_temp) / "verdicts"
    return CHECKOUT_VERDICT_DIR


class Status(StrEnum):
    """The five things a lane can have done. `status` in the contract."""

    PASS = "pass"
    FAIL = "fail"
    SKIP = "skip"
    TIMED_OUT = "timed_out"
    ERROR = "error"


# A lane that timed out did not pass — the gate goes red on it. It reads
# `timed_out` rather than `fail` because the two need opposite reactions: a
# failure has a finding to go read, a timeout has a cap to go raise or a diff
# to go split, and printing "failure" for the second sent agents hunting a
# finding that was never written.
FAILING_STATUSES = frozenset({Status.FAIL, Status.ERROR, Status.TIMED_OUT})

# Worst first — what consolidate reports for the run as a whole.
STATUS_PRECEDENCE = (Status.ERROR, Status.FAIL, Status.TIMED_OUT, Status.SKIP, Status.PASS)

ANNOTATION_LEVEL = {
    Status.PASS: "notice",
    Status.SKIP: "warning",
    Status.TIMED_OUT: "warning",
    Status.FAIL: "error",
    Status.ERROR: "error",
}


# One line of the gate's table: which lane, what it did, and the sentence a
# reader starts from.
Row = tuple[str, "Status", str]


class VerdictDoc(TypedDict):
    """The on-disk contract: verify-logs/verdicts/<lane>.json."""

    lane: str
    status: str
    summary: str
    findings: list[Finding]
    advice: list[str]


def _escape(text: str) -> str:
    """GitHub's workflow-command escaping — a raw newline ends the annotation."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def verdict_path(lane: str, out_dir: Path) -> Path:
    # A lane id may name a sub-unit (`test-python/unit-a`, `mutation/app-x`),
    # and that slash is a real directory: the shard jobs of one matrix then
    # write side by side instead of racing for one file name.
    return out_dir / f"{lane}.json"


def lane_already_reported(lane: str, out_dir: Path) -> bool:
    """Has anything in this tree already claimed ``lane``?

    By CONTENT, not by file name. Two producers may write one lane id under
    different names — the mutation gate writes lane `mutation/shard-2` as
    `mutation/_shard-2.json`, where `verdict_path` would look for
    `mutation/shard-2.json` — and checking the path alone would let this
    action's status-derived fallback sit beside the real, finding-carrying
    verdict under the same lane id.
    """
    if not out_dir.is_dir():
        return False
    return any(json.loads(p.read_text())["lane"] == lane for p in out_dir.rglob("*.json"))


# Set in the job's environment when a failing verdict is written, and cleared by
# the upload composite's `partial` mode: the upload step after every check runs
# only while this is set, so a red check's verdict reaches `mise ci:remote`
# minutes before its job ends instead of with it.
PENDING_UPLOAD_ENV = "GAIA_VERDICT_PENDING"


def flag_pending_upload() -> None:
    """Ask the job's next upload step to ship the verdicts written so far."""
    job_env = os.environ.get("GITHUB_ENV")
    if job_env:
        with Path(job_env).open("a") as handle:
            handle.write(f"{PENDING_UPLOAD_ENV}=1\n")


def write_verdict(doc: VerdictDoc, out_dir: Path) -> Path:
    path = verdict_path(doc["lane"], out_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    if Status(doc["status"]) in FAILING_STATUSES:
        flag_pending_upload()
    return path


def location(finding: Finding) -> str:
    """Return `file:line`, or "" for a finding the tool gave no location."""
    if not finding["file"]:
        return ""
    return f"{finding['file']}:{finding['line']}" if finding["line"] else finding["file"]


def _summary_block(doc: VerdictDoc) -> str:
    status = doc["status"]
    lines = [f"### {doc['lane']} — {status}", "", doc["summary"], ""]
    for finding in doc["findings"]:
        where = location(finding)
        lines.append(f"- `{where}` {finding['message']}" if where else f"- {finding['message']}")
        detail = finding.get("detail")
        if detail:
            lines += [
                "",
                "<details><summary>detail</summary>",
                "",
                "```",
                detail,
                "```",
                "",
                "</details>",
                "",
            ]
    lines += [f"- advice: {a}" for a in doc["advice"]]
    return "\n".join(lines) + "\n"


def announce(doc: VerdictDoc, *, annotated: frozenset[str] = frozenset()) -> None:
    """Annotate every finding, append the step-summary block, print the verdict.

    All three, or none — forgetting one of them separately is the bug this
    whole module exists to make impossible. `annotated` holds the locations the
    tool already annotated itself; those are not annotated twice.
    """
    status = Status(doc["status"])
    level = ANNOTATION_LEVEL[status]
    for finding in doc["findings"]:
        if finding["file"] and location(finding) in annotated:
            continue
        where = (
            f"file={finding['file']},line={finding['line']}"
            if finding["file"]
            else f"title={doc['lane']}"
        )
        print(f"::{level} {where}::{_escape(finding['message'])}")

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with Path(summary_file).open("a") as handle:
            handle.write(_summary_block(doc))

    # The LAST line of a step is its one-line verdict (lib/log.sh). A failing
    # lane gets a top-level annotation of its own: the findings list can be
    # empty (a lane that died before it could name anything), and a red lane
    # with no annotation at all is exactly the log nobody can triage.
    line = f"{doc['lane']}: {status.upper()} — {doc['summary']}"
    if status in FAILING_STATUSES:
        print(f"::error::{_escape(line)}", file=sys.stderr)
    elif status is Status.SKIP:
        print(f"::warning::{_escape(line)}", file=sys.stderr)
    else:
        print(line, file=sys.stderr)


def report(
    lane: str,
    status: Status,
    summary: str,
    *,
    findings: list[Finding] | None = None,
    advice: list[str] | None = None,
    out_dir: Path | None = None,
) -> VerdictDoc:
    """Write and announce one lane's verdict. Every producer goes through here."""
    doc: VerdictDoc = {
        "lane": lane,
        "status": str(status),
        "summary": summary,
        "findings": findings or [],
        "advice": advice or [],
    }
    write_verdict(doc, out_dir or default_out_dir())
    announce(doc)
    return doc


def _verdict_parser(prog: str, *, default_lane: str) -> argparse.ArgumentParser:
    """Return the flags every verdict-producing subcommand shares."""
    parser = argparse.ArgumentParser(prog=f"verdict.py {prog}")
    parser.add_argument("--lane", default=default_lane)
    parser.add_argument("--out", type=Path, default=default_out_dir())
    parser.add_argument(
        "--path-prefix",
        default="",
        help="prepended to every finding's path so it is repo-relative",
    )
    return parser


# ---------------------------------------------------------------------------
# emit
#
# The only producer. A lane calls it once, with everything it knows.
# ---------------------------------------------------------------------------


class EmitUsageError(ValueError):
    """A malformed `--finding` / `--detail-file`, reported as usage, not a crash."""


# What a lane's verdict is when the lane itself never wrote one and all we have
# is the CALLER's `job.status`. This mapping lives here rather than as three
# `if:`-guarded steps in the composite because a composite's `success()` /
# `failure()` / `cancelled()` evaluate that COMPOSITE's own prior steps, not the
# job — so the failure branch never fires and every lane reported `pass`. Run
# 34584038269 shard 5/6 died in `setup-python-test-env` and uploaded
# `{"lane": "mutation/shard-4", "status": "pass"}`. A false pass is the single
# outcome this contract exists to prevent, so the status is now an input the
# caller fills from `${{ job.status }}` and the branching is right here, where a
# test can reach it.
JOB_STATUS_VERDICT: dict[str, tuple[Status, str, list[str]]] = {
    "success": (Status.PASS, "passed", []),
    "failure": (
        Status.FAIL,
        "the lane failed and has not adopted the verdict contract — "
        "its reason is only in this job's log",
        ["Open this job's log. Then give the lane a `ci_verdict_die` so the next reader need not."],
    ),
    "cancelled": (
        Status.TIMED_OUT,
        "cancelled before it reported — it hit its timeout-minutes cap, or the run was superseded",
        [
            "Split the diff or raise this job's timeout-minutes. There is no finding to read: "
            "the lane never reached the end."
        ],
    ),
    "skipped": (Status.SKIP, "skipped", []),
}


def _take_findings(args: list[str]) -> tuple[list[Finding], list[str]]:
    """Pull the ordered `--finding` / `--detail-file` pairs out of the arg list.

    Hand-parsed rather than given to argparse because `--detail-file` binds to
    the `--finding` it FOLLOWS: argparse has no notion of one option modifying
    the previous one, and the custom-Action version of this needed a parameter
    it never used.
    """
    findings: list[Finding] = []
    rest: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        index += 1
        if token not in ("--finding", "--detail-file"):
            rest.append(token)
            continue
        if index >= len(args):
            raise EmitUsageError(f"{token} needs a value")
        value = args[index]
        index += 1
        if token == "--detail-file":
            if not findings:
                raise EmitUsageError("--detail-file must follow the --finding it belongs to")
            findings[-1]["detail"] = Path(value).read_text()
            continue
        parts = value.split(":", 2)
        if len(parts) != 3 or not parts[1].strip().isdigit():
            raise EmitUsageError(f"--finding must be <file>:<line>:<message>, got {value!r}")
        findings.append({"file": parts[0], "line": int(parts[1]), "message": parts[2]})
    return findings, rest


def cmd_emit(args: list[str]) -> int:
    """Write one lane's verdict and exit 0 even on failure; `ci_verdict_die` is what dies."""
    parser = _verdict_parser("emit", default_lane="")
    parser.add_argument("--status", choices=[str(s) for s in Status])
    parser.add_argument("--summary")
    parser.add_argument(
        "--job-status",
        choices=sorted(JOB_STATUS_VERDICT),
        help=(
            "the CALLER's ${{ job.status }}. Derives status, summary and advice for a "
            "lane that wrote no verdict of its own. A composite cannot read this itself: "
            "its success()/failure()/cancelled() see only its OWN prior steps."
        ),
    )
    parser.add_argument("--advice", action="append", default=[])
    # A lane that died at its cap wrote nothing; the trailing step that notices
    # must not overwrite a real verdict when the lane DID report.
    parser.add_argument("--only-if-missing", action="store_true")
    try:
        findings, rest = _take_findings(args)
    except EmitUsageError as exc:
        parser.error(str(exc))
    opts = parser.parse_args(rest)
    if not opts.lane:
        parser.error("--lane is required")
    if bool(opts.status) == bool(opts.job_status):
        parser.error("give exactly one of --status (with --summary) or --job-status")

    derived_status, derived_summary, derived_advice = JOB_STATUS_VERDICT.get(
        opts.job_status or "", (Status.ERROR, "", [])
    )
    status = Status(opts.status) if opts.status else derived_status
    summary = opts.summary or derived_summary
    if not summary:
        parser.error("--status needs a --summary")

    if opts.only_if_missing and lane_already_reported(opts.lane, opts.out):
        return 0
    report(
        opts.lane,
        status,
        summary,
        findings=findings,
        advice=opts.advice or derived_advice,
        out_dir=opts.out,
    )
    return 0


# ---------------------------------------------------------------------------
# consolidate
#
# The gate's verdict, and the enforcement: `--expect` is the list of lanes that
# MUST have reported. A lane with no file is `NO VERDICT` and fails the gate —
# that is what makes a lane unable to stop running quietly.
#
# Each `--expect` entry may carry the lane's GitHub job result (`lane=result`),
# which is the only way to tell the two silences apart: a `skipped` lane
# legitimately writes nothing (its language was untouched), while a `success`
# lane that wrote nothing has lost its reporting. The result is cross-checked
# against the verdicts rather than dropped once any of them turn up — see
# RESULT_OVERRIDE — and `lane@family*<n>` additionally demands one verdict per
# PLANNED matrix member, so a shard that died before its upload cannot be
# spoken for by the shard beside it.
# ---------------------------------------------------------------------------

# Verdict a lane's job result implies when the lane itself wrote no file.
RESULT_FALLBACK: dict[str, tuple[Status, str]] = {
    "skipped": (Status.SKIP, "skipped — change detection proved this lane had nothing to check"),
    "cancelled": (Status.TIMED_OUT, "cancelled — the lane hit its cap or the run was superseded"),
    "failure": (Status.ERROR, "NO VERDICT — the lane failed before it could report one"),
    "success": (Status.ERROR, "NO VERDICT — the lane passed but reported nothing"),
}
_NO_VERDICT = (Status.ERROR, "NO VERDICT — this lane never reported")

# `<job>@result-only`: a lane that CANNOT report. The upload composite is a path
# in the checked-out tree, so a job with no checkout at all or one pinned to
# another revision (a composite this branch adds does not exist in its tree)
# can never run it. Such a lane is
# DECLARED here rather than quietly dropped from the list: the gate still fails
# on its job result, it just has no artifact to wait for. Silence from an
# undeclared lane stays a failure, which is the whole point of the list.
RESULT_ONLY_FAMILY = "result-only"
RESULT_ONLY: dict[str, tuple[Status, str]] = {
    "success": (Status.PASS, "passed (result-only — this job cannot run a local composite)"),
    "skipped": (Status.SKIP, "skipped"),
    "failure": (Status.FAIL, "the job failed — its reason is in its own log, not in a verdict"),
    "cancelled": (Status.TIMED_OUT, "cancelled — it hit its cap, or the run was superseded"),
}
_RESULT_ONLY_UNKNOWN = (Status.ERROR, "result-only, but the job result did not reach the gate")

# What a lane's JOB RESULT says when its verdicts do not say it themselves. A
# lane writes its verdict and then keeps running — releasing the test services,
# stopping the sidecar, uploading — and `emit --only-if-missing` stands down on
# a lane that already reported, so a step that reds the job AFTER the verdict is
# written leaves no trace in the tree at all. The result is then the only
# witness, and a gate that read the verdicts alone went green over a job GitHub
# calls failed. Only consulted when no verdict is already failing: a red lane
# that named its own finding must not be reported twice.
RESULT_OVERRIDE: dict[str, tuple[Status, str]] = {
    "failure": (
        Status.FAIL,
        "the job failed but every verdict it uploaded passed — a step outside the lane "
        "(setup, teardown, the upload) went red after the lane reported",
    ),
    "cancelled": (
        Status.TIMED_OUT,
        "cancelled after reporting — whatever it had not finished is missing from these verdicts",
    ),
}


def _is_member(lane: str, family: str) -> bool:
    """Is ``lane`` one MEMBER of ``family`` rather than a sub-unit of a member?

    A matrix member reports under `<family>/<member>` — `mutation/shard-3`,
    `test-python/unit-a` — and anything deeper belongs to one of them: the
    mutation shards write one verdict per mutated MODULE
    (`mutation/app/services/x.py`), many per shard. Counting every verdict in
    the family would let one shard's modules stand in for a shard that never ran.
    """
    return lane == family or "/" not in lane[len(family) + 1 :]


def _load_verdicts(directory: Path) -> dict[str, VerdictDoc]:
    found: dict[str, VerdictDoc] = {}
    for path in sorted(directory.rglob("*.json")):
        doc = cast("VerdictDoc", json.loads(path.read_text()))
        found[doc["lane"]] = doc
    return found


def _belongs(lane: str, family: str) -> bool:
    return lane == family or lane.startswith(f"{family}/")


def _matching_lanes(family: str, found: dict[str, VerdictDoc]) -> list[str]:
    """Every verdict belonging to one expected lane.

    A lane may report as a FAMILY of sub-units: `test-python` as one verdict per
    slice, `test-mutation` as one per mutated module across every shard. How
    many there are is decided at runtime (by the matrix, by `mutation.py plan`),
    so the gate expects the family and is satisfied by at least one member —
    a per-shard `--expect` list in YAML would drift from the planner on the
    first large diff.
    """
    return sorted(k for k in found if _belongs(k, family))


def _missing_members(lane: str, family: str, matched: list[str], planned: str) -> list[Row]:
    """Return the row a family owes when fewer members reported than were planned.

    `<job>@<family>*<n>` is how the runtime size of a matrix reaches the gate —
    `mutation.py plan` already emits the shard count it packed the diff into.
    Without it a family is satisfied by ANY member, so a shard killed before its
    `if: always()` upload (a job-level cap, a superseded run) is spoken for by
    its siblings and the modules it carried go unmutated, silently.
    """
    if not planned:
        return []
    reported = sum(1 for key in matched if _is_member(key, family))
    if reported >= int(planned):
        return []
    return [
        (
            lane,
            Status.ERROR,
            f"NO VERDICT — {reported} of {planned} planned matrix member(s) reported; "
            "the rest were cancelled or never uploaded, so their work is unproven",
        )
    ]


def _row_for(entry: str, found: dict[str, VerdictDoc]) -> list[Row]:
    """Return the table rows one `--expect` entry produces, and nothing else.

    Its own function because "what does this entry resolve to" is a separate
    question from "what does the gate do about it" — and because the four cases
    (result-only, family with members, family without, plain lane) had grown
    into a branch count the PLR ratchet was right to flag.
    """
    job, _, result = entry.partition("=")
    job, _, planned = job.partition("*")
    lane, _, family = job.partition("@")
    if family == RESULT_ONLY_FAMILY:
        return [(lane, *RESULT_ONLY.get(result, _RESULT_ONLY_UNKNOWN))]
    matched = _matching_lanes(family or lane, found)
    if not matched:
        return [(lane, *RESULT_FALLBACK.get(result, _NO_VERDICT))]
    rows = [(key, Status(found[key]["status"]), found[key]["summary"]) for key in matched]
    rows += _missing_members(lane, family or lane, matched, planned)
    if result in RESULT_OVERRIDE and not any(status in FAILING_STATUSES for _, status, _ in rows):
        rows.append((lane, *RESULT_OVERRIDE[result]))
    return rows


def consolidated_rows(expect: str, found: dict[str, VerdictDoc]) -> list[Row]:
    """One row per expected lane, then every verdict nobody expected."""
    rows = [_row_for(e.strip(), found) for e in expect.split(",") if e.strip()]
    claimed = {lane for group in rows for lane, _, _ in group}
    flat = [row for group in rows for row in group]

    # A verdict nobody expected still gets read. Dropping it would let a lane go
    # quiet by renaming itself, which is the failure this gate is for — and a
    # red one still has to red the gate.
    flat += [
        (key, Status(found[key]["status"]), found[key]["summary"])
        for key in sorted(set(found) - claimed)
    ]
    return flat


# ---------------------------------------------------------------------------
# dir
#
# The resolution, as a value other scripts can read. Re-deriving it in bash is
# how it goes wrong: `${GAIA_VERDICT_DIR:-$REPO_ROOT/verify-logs/verdicts}`
# looks equivalent but has no RUNNER_TEMP rung, so on a runner it names the
# checkout while the composite uploads from the runner's temp dir — every
# verdict written through it would miss the gate. One resolution, one owner.
# ---------------------------------------------------------------------------


def cmd_dir(args: list[str]) -> int:
    """Print the directory `emit` writes to. One line, nothing else."""
    argparse.ArgumentParser(prog="verdict.py dir").parse_args(args)
    print(default_out_dir())
    return 0


# ---------------------------------------------------------------------------
# check-ownership
#
# A job uploads a DIRECTORY, so it ships whatever is in it. Anything else in the
# job that writes a verdict — most obviously a test of the verdict machinery
# itself — rides along and reaches the gate as a lane nobody can find. Run
# 34586506166 consolidated `mutation/app/does_not_exist.py`, which is a fixture
# path from `test-harness-tools`'s own end-to-end test.
#
# "Belongs" is the same prefix rule `--expect` families use: a verdict belongs
# to this job if its lane IS the job's family or sits under `<family>/`. The
# family is the composite's `family` input, defaulting to its `lane` — the
# mutation shards pass `mutation`, because mutation.py writes one verdict per
# module under that namespace rather than under the shard's own lane.
# ---------------------------------------------------------------------------


def cmd_check_ownership(args: list[str]) -> int:
    """Exit 1 naming any verdict in the directory that this job does not own."""
    parser = argparse.ArgumentParser(prog="verdict.py check-ownership")
    parser.add_argument("--family", required=True)
    parser.add_argument("--out", type=Path, default=default_out_dir())
    opts = parser.parse_args(args)

    if not opts.out.is_dir():
        return 0
    lanes = [
        (path, json.loads(path.read_text())["lane"]) for path in sorted(opts.out.rglob("*.json"))
    ]
    strays = [(path, lane) for path, lane in lanes if not _belongs(lane, opts.family)]
    if not strays:
        return 0
    for path, lane in strays:
        print(f"::error file={path}::verdict for lane '{lane}', which this job does not own")
    print(
        f"::error::{len(strays)} foreign verdict(s) in {opts.out} — this job owns "
        f"'{opts.family}' and lanes under it. Something else in this job wrote there; "
        "uploading them would put lanes nobody can find in front of the gate.",
        file=sys.stderr,
    )
    return 1


GATE_LANE = "quality-gate"


def _write_gate_verdict(rows: list[Row], out_dir: Path) -> None:
    """Write the gate's verdict without announcing it — consolidate prints its own table.

    A reader of a red gate wants which lanes, not the gate's log: each lane that
    did not pass is one finding, named so its own verdict can be opened next.
    """
    bad = [(lane, status, summary) for lane, status, summary in rows if status in FAILING_STATUSES]
    findings: list[Finding] = [
        {"file": "", "line": 0, "message": f"{lane}: {str(status).upper()} — {summary}"}
        for lane, status, summary in bad
    ]
    write_verdict(
        {
            "lane": GATE_LANE,
            "status": str(Status.FAIL if bad else Status.PASS),
            "summary": f"{len(bad)} of {len(rows)} lane(s) did not pass"
            if bad
            else f"{len(rows)} lane(s) reported, none failing",
            "findings": findings,
            "advice": ["Each lane's own verdict carries its findings at file:line."] if bad else [],
        },
        out_dir,
    )


def cmd_consolidate(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="verdict.py consolidate")
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--expect",
        required=True,
        help=(
            "comma-separated `<job>[@<family>][*<planned members>][=<github job result>]` "
            "entries. "
            "<job> is the gate's needs entry, and by default also the lane id to "
            "look for; @<family> names a different one when the job and its lane "
            "ids differ (test-mutation@mutation — the mutation gate reports one "
            "verdict per MODULE, not one per job). A family is satisfied by any "
            "verdict whose lane is it or starts with `<family>/`, because how "
            "many members there are is decided at runtime; `*<n>` pins that "
            "number where the planner knows it, so a matrix member cancelled "
            "before it could upload cannot be spoken for by its siblings. A "
            "failure/cancelled job result reds the lane even when every verdict "
            "it did upload passed — a step that goes red AFTER the lane reported "
            "leaves no other trace. "
            "The family `result-only` (<job>@result-only) marks a job that "
            "CANNOT report — no checkout, or a checkout pinned to another revision, "
            "so it can never run the local upload composite. It is still enforced on "
            "its job result; it just has no verdict to wait for. Declaring it is the "
            "point: an undeclared lane that reports nothing still fails the gate."
        ),
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="also write the gate's own verdict here: one finding per lane that did not pass",
    )
    opts = parser.parse_args(args)

    found = _load_verdicts(opts.directory) if opts.directory.is_dir() else {}
    # A re-run gate downloads the verdict an earlier attempt of itself uploaded;
    # it is this gate's output, never one of its lanes.
    found.pop(GATE_LANE, None)
    rows = consolidated_rows(opts.expect, found)
    if opts.out:
        _write_gate_verdict(rows, opts.out)

    print("::group::Per-lane verdicts")
    for lane, status, summary in rows:
        print(f"  {lane + ':':<28} {status!s:<10} {summary}")
    print("::endgroup::")

    bad = [(lane, status, summary) for lane, status, summary in rows if status in FAILING_STATUSES]
    for lane, status, summary in bad:
        print(f"::error::{lane}: {str(status).upper()} — {_escape(summary)}")
        doc = found.get(lane)
        for finding in doc["findings"] if doc else []:
            print(f"    {location(finding) or '-'}  {finding['message']}")

    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        table = ["| lane | status | summary |", "| --- | --- | --- |"]
        table += [f"| `{lane}` | {status} | {summary} |" for lane, status, summary in rows]
        with Path(summary_file).open("a") as handle:
            handle.write("\n".join(table) + "\n")

    worst = next((s for s in STATUS_PRECEDENCE if any(r[1] is s for r in rows)), Status.PASS)
    if bad:
        print(
            f"quality-gate: {str(worst).upper()} — {len(bad)} of {len(rows)} lane(s) did not pass"
        )
        return 1
    print(f"quality-gate: PASSED — {len(rows)} lane(s) reported")
    return 0


# ---------------------------------------------------------------------------
# regression-proof-select
#
# Reads pairs of (test file in the PR, same file at the base revision — or a
# missing path when the file is new) and prints one pytest node id per line for
# every `@pytest.mark.regression` test function present in the PR copy but
# absent from the base copy. Only those must go red on base: a marked test whose
# fix already merged is green on base by design and proves nothing about this PR.
# ---------------------------------------------------------------------------

REGRESSION_MARK = "regression"


def _is_regression_mark(node: ast.expr) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    return isinstance(target, ast.Attribute) and target.attr == REGRESSION_MARK


def _mentions_regression_mark(node: ast.AST) -> bool:
    return any(_is_regression_mark(sub) for sub in ast.walk(node) if isinstance(sub, ast.expr))


def _pytestmark_is_regression(body: list[ast.stmt]) -> bool:
    for stmt in body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets
        ):
            if _mentions_regression_mark(stmt.value):
                return True
    return False


def _test_ids(source: str, *, marked_only: bool) -> set[str]:
    """Return test node ids in ``source``; with ``marked_only``, only regression-marked ones.

    The mark counts on the function, its class, the module's ``pytestmark``, or
    a ``pytest.param`` case.
    """
    tree = ast.parse(source)
    module_marked = _pytestmark_is_regression(tree.body)
    ids: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef | ast.Module):
            continue
        prefix = f"{node.name}::" if isinstance(node, ast.ClassDef) else ""
        scope_marked = module_marked or (
            isinstance(node, ast.ClassDef)
            and (
                any(_is_regression_mark(d) for d in node.decorator_list)
                or _pytestmark_is_regression(node.body)
            )
        )
        for child in node.body:
            if not isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if not child.name.startswith("test_"):
                continue
            if marked_only and not (
                scope_marked or any(_mentions_regression_mark(d) for d in child.decorator_list)
            ):
                continue
            ids.add(f"{prefix}{child.name}")
    return ids


def _mark_present_in_text(source: str) -> bool:
    return f"mark.{REGRESSION_MARK}" in source


def cmd_regression_proof_scope(args: list[str]) -> int:
    """Print the changed test files one tier's regression-proof run owns."""
    parser = argparse.ArgumentParser(prog="verdict.py regression-proof-scope")
    parser.add_argument("--services", choices=("true", "false"), required=True)
    parser.add_argument("files", nargs="*", help="repo-relative apps/api/tests paths")
    opts = parser.parse_args(args)
    slices = test_slices.load()
    wants_services = opts.services == "true"
    for path in opts.files:
        if test_slices.needs_services(path.removeprefix("apps/api/"), slices) == wants_services:
            print(path)
    return 0


def cmd_regression_proof_select(args: list[str]) -> int:
    if not args or len(args) % 2:
        print(
            "usage: verdict.py regression-proof-select <pr_file> <base_file> ...",
            file=sys.stderr,
        )
        return 2
    for pr_file, base_file in zip(args[::2], args[1::2], strict=True):
        pr_path, base_path = Path(pr_file), Path(base_file)
        pr_source = pr_path.read_text()
        marked = _test_ids(pr_source, marked_only=True)
        if _mark_present_in_text(pr_source) and not marked:
            print(
                f"ERROR: regression-proof — {pr_file} mentions pytest.mark.{REGRESSION_MARK} but no "
                "test could be attributed to it (unsupported placement). Put the mark on the test "
                "function, its class, the module's pytestmark, or a pytest.param case.",
                file=sys.stderr,
            )
            return 1
        existing = (
            _test_ids(base_path.read_text(), marked_only=False) if base_path.exists() else set()
        )
        for test_id in sorted(marked - existing):
            print(f"{pr_file}::{test_id}")
    return 0


# ---------------------------------------------------------------------------
# regression-proof-verdict
#
# Reads the JUnit XML of the base-revision run (see `pytest.sh regression-proof`)
# and applies one rule per `@pytest.mark.regression` test:
#
#     it must FAIL — an assertion that goes red without the fix.
#
# PASSED is the obvious rejection: a test green on base does not pin the bug it
# claims to. ERROR-only is rejected too, and that is the subtler half. An error
# is a test that never reached its assertions — a missing fixture, an import of
# a symbol the base does not have, a service that would not start. It looks like
# proof in a summary line ("did not pass") while proving nothing about the bug,
# which is exactly how this gate spent its life reporting success it had not
# earned. A test that both fails and then errors in teardown is fine: the
# assertion still ran.
# ---------------------------------------------------------------------------


# The last `<path>.py:<line>:` line of a pytest traceback is where the assertion
# actually blew up. That is the only place a real report records it: pytest's
# default xunit2 family writes NO file/line attributes on <testcase> (only the
# deprecated xunit1 does), so a reader of the attributes alone annotates every
# failure at line 1 of nothing — which is what the first cut of this did, and
# what a hand-written fixture could never have caught.
_TRACEBACK_LOCATION = re.compile(r"^(?P<file>\S+\.py):(?P<line>\d+): ", re.MULTILINE)


def _location_from_traceback(text: str) -> tuple[str, int] | None:
    matches = cast("list[tuple[str, str]]", _TRACEBACK_LOCATION.findall(text))
    if not matches:
        return None
    file_path, line = matches[-1]
    return file_path, int(line)


JUNIT_ERROR_LINES = 20
JUNIT_TAIL_LINES = 25


def _junit_detail(text: str) -> str:
    """Put the `E ` lines first — the assertion a reader opens it for — then the traceback's tail."""
    lines = text.splitlines()
    errors = [line[1:].strip() for line in lines if line.startswith("E ")][:JUNIT_ERROR_LINES]
    tail = lines[-JUNIT_TAIL_LINES:]
    return "\n".join([*errors, "--", *tail] if errors else tail)


class JUnitCase(NamedTuple):
    """One `<testcase>`, flattened to what a verdict needs from it."""

    name: str
    file: str
    line: int
    failed: bool
    errored: bool
    skipped: bool
    detail: str
    # The module never imported, so no test in it ran: pytest's own word for it.
    collection_failure: bool = False
    # Setup, call and teardown.
    seconds: float = 0.0


# The <error> message pytest writes for a test module it could not import.
COLLECTION_FAILURE = "collection failure"


def _first_tree_location(text: str) -> tuple[str, int] | None:
    """Return the first rootdir-relative frame: the test tree's own line, not the base code below it."""
    for file_path, line in cast("list[tuple[str, str]]", _TRACEBACK_LOCATION.findall(text)):
        if not file_path.startswith("/"):
            return file_path, int(line)
    return None


def _read_junit(path: str, path_prefix: str = "") -> list[JUnitCase]:
    """Parse a pytest JUnit report into cases with their source location.

    ``path_prefix`` makes the paths repo-relative: pytest records them relative
    to its own rootdir (``tests/...`` when run from apps/api), and an annotation
    on a path GitHub cannot resolve renders nowhere.
    """
    # Imported here, not at module level: only the JUnit readers need a
    # third-party parser, and only they are invoked through `uv run
    # --no-project` (which resolves the PEP 723 block above). Every other
    # subcommand runs under a plain python3 that has no defusedxml.
    from defusedxml.ElementTree import parse as parse_xml

    report = parse_xml(path)
    cases: list[JUnitCase] = []
    for case in report.iter("testcase"):
        problems = [n for tag in ("failure", "error") for n in case.iter(tag)]
        text = "\n".join(p.text or p.get("message", "") for p in problems)
        collection_failure = any(p.get("message") == COLLECTION_FAILURE for p in problems)
        location = (
            _first_tree_location(text) if collection_failure else _location_from_traceback(text)
        )
        if location is None:
            # xunit1 is the only family that puts file/line on the testcase, and
            # it is the deprecated one; when the traceback gave us nothing, fall
            # back to these. `line` is 0-based there, annotations are 1-based.
            location = (case.get("file", ""), int(case.get("line", "0")) + 1)
        cases.append(
            JUnitCase(
                name=f"{case.get('classname', '')}::{case.get('name', '')}".lstrip(":"),
                file=f"{path_prefix}{location[0]}",
                line=location[1],
                failed=case.find("failure") is not None,
                errored=case.find("error") is not None,
                skipped=case.find("skipped") is not None,
                detail=_junit_detail(text),
                collection_failure=collection_failure,
                seconds=float(case.get("time", "0")),
            )
        )
    return cases


def _test_file(classname: str) -> str | None:
    """Return the file a dotted JUnit classname (module, then classes) names, from the cwd."""
    parts = classname.split(".")
    for end in range(len(parts), 0, -1):
        path = "/".join(parts[:end]) + ".py"
        if Path(path).is_file():
            return path
    return None


def _write_timings(cases: list[JUnitCase], out: Path) -> None:
    """Write the seconds each test file took, which the next run's slice plan packs by."""
    seconds: dict[str, float] = {}
    for case in cases:
        if path := _test_file(case.name.split("::", 1)[0]):
            seconds[path] = seconds.get(path, 0.0) + case.seconds
    out.write_text(json.dumps(seconds, sort_keys=True))


# ---------------------------------------------------------------------------
# pytest-verdict
#
# The test lanes had no structured output at all: the verdict of a slice was
# the last hundred lines of a 20k-line log, with no annotation anywhere — so a
# red slice showed nothing on the PR's Files tab. The JUnit report they already
# write carries the traceback each failure's location can be read out of.
# ---------------------------------------------------------------------------


def _failure_label(case: JUnitCase, accepted: bool) -> str:
    """Name how a test went wrong: FLAKY when the flake gate's rerun passed it."""
    if accepted:
        return "FLAKY"
    return "ERROR" if case.errored and not case.failed else "FAILED"


def _report_retry(
    opts: argparse.Namespace, cases: list[JUnitCase], broken: list[JUnitCase]
) -> None:
    """Report a slice whose failures the queue retried: passed only if the retry passed them all."""
    try:
        retry = _read_junit(opts.retried, opts.path_prefix)
    except OSError:
        retry = []
    retry_broken = {c.name for c in retry if c.failed or c.errored}
    retry_passed = {c.name for c in retry if not (c.failed or c.errored or c.skipped)}
    healed = not opts.exit_code and {c.name for c in broken} <= retry_passed

    def label(case: JUnitCase) -> str:
        if case.name in retry_broken:
            return "FAILED AGAIN ON RETRY"
        return "RETRIED" if case.name in retry_passed else "FAILED"

    findings: list[Finding] = [
        {"file": c.file, "line": c.line, "message": f"{label(c)} {c.name}", "detail": c.detail}
        for c in broken
    ]
    run = f"run {opts.run_id}" if opts.run_id else "this run"
    if healed:
        report(
            opts.lane,
            Status.PASS,
            f"{len(cases)} test(s) ran; {len(broken)} failed, then passed on the merge queue's "
            f"one retry ({run}) — the diff reaches none of them",
            findings=findings,
            advice=[
                "Each RETRIED test is a flake to fix: its first failure is in the step's output."
            ],
            out_dir=opts.out,
        )
        return
    report(
        opts.lane,
        Status.FAIL,
        f"{len(broken)} of {len(cases)} test(s) did not pass, and the merge queue's retry "
        f"({run}) did not pass them either",
        findings=findings,
        advice=[
            "Reproduce one test at a time: `uv run pytest <nodeid> -p no:xdist -o addopts=''`."
        ],
        out_dir=opts.out,
    )


def _slow_baseline(path: Path | None) -> set[str]:
    """Read legacy slow-test entries (one classname::name per non-comment line)."""
    if path is None or not path.is_file():
        return set()
    return {
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }


def _slow_test_findings(
    cases: list[JUnitCase], max_seconds: float, baseline: set[str], path_prefix: str = ""
) -> list[Finding]:
    """Return a finding for every passed test exceeding max_seconds outside the baseline."""
    findings: list[Finding] = []
    for case in cases:
        if case.failed or case.errored or case.skipped or case.seconds <= max_seconds:
            continue
        classname = case.name.split("::", 1)[0]
        base_name = case.name.split("[", 1)[0]
        if case.name in baseline or base_name in baseline or classname in baseline:
            continue
        resolved = case.file
        if not resolved or resolved.endswith("/"):
            if path := _test_file(classname):
                resolved = f"{path_prefix}{path}"
        findings.append(
            {
                "file": resolved,
                "line": case.line,
                "message": f"SLOW {case.name} ({case.seconds:.1f}s > {max_seconds:g}s budget)",
                "detail": (
                    f"{case.name} took {case.seconds:.2f}s (setup + call + teardown), "
                    f"exceeding the {max_seconds:g}s per-test speed budget for this slice."
                ),
            }
        )
    return findings


def cmd_pytest_verdict(args: list[str]) -> int:
    """Emit a slice's verdict from the JUnit report it already wrote."""
    parser = _verdict_parser("pytest-verdict", default_lane="")
    parser.add_argument("junit")
    # The slice's own exit code: pytest can fail for reasons JUnit does not
    # record (a collection abort, the flake gate), and a verdict that says
    # `pass` over a red step is worse than none. Required: a failed JUnit under
    # exit 0 means the flake gate accepted a rerun, which only the caller knows.
    parser.add_argument("--exit-code", type=int, required=True)
    # The merge queue's one retry of failures the diff cannot reach (pytest.sh slice).
    parser.add_argument("--retried", help="the retry's JUnit report")
    parser.add_argument("--run-id", default="", help="the run the retry happened in")
    parser.add_argument("--timings", type=Path, help="where to write the seconds per test file")
    parser.add_argument(
        "--max-test-seconds",
        type=float,
        default=None,
        help="fail the slice if any passed test outside --slow-baseline exceeds this many seconds",
    )
    parser.add_argument(
        "--slow-baseline",
        type=Path,
        default=None,
        help="ratcheted baseline file of legacy slow tests exempt from --max-test-seconds",
    )
    opts = parser.parse_args(args)
    if not opts.lane:
        parser.error("--lane is required")

    try:
        cases = _read_junit(opts.junit, opts.path_prefix)
    except OSError:
        report(
            opts.lane,
            Status.ERROR if opts.exit_code else Status.SKIP,
            f"no JUnit report at {opts.junit} — pytest collected nothing or never ran",
            out_dir=opts.out,
        )
        return 0

    if opts.timings:
        _write_timings(cases, opts.timings)
    broken = [c for c in cases if c.failed or c.errored]
    if opts.retried:
        _report_retry(opts, cases, broken)
        return 0
    # The JUnit is the first run's: the flake gate's rerun writes none, so a
    # failure it accepted is still recorded here under a step that exited 0.
    accepted = bool(broken) and not opts.exit_code
    findings: list[Finding] = [
        {
            "file": c.file,
            "line": c.line,
            "message": f"{_failure_label(c, accepted)} {c.name}",
            "detail": c.detail,
        }
        for c in broken
    ]
    if accepted:
        report(
            opts.lane,
            Status.PASS,
            f"{len(cases)} test(s) passed, {len(broken)} only on the flake gate's rerun",
            findings=findings,
            advice=["Stabilise the FLAKY tests: the first-run traceback is in the step's output."],
            out_dir=opts.out,
        )
        return 0
    if broken:
        report(
            opts.lane,
            Status.FAIL,
            f"{len(broken)} of {len(cases)} test(s) did not pass",
            findings=findings,
            advice=[
                "Reproduce one test at a time: `uv run pytest <nodeid> -p no:xdist -o addopts=''`."
            ],
            out_dir=opts.out,
        )
        return 0
    if opts.exit_code:
        report(
            opts.lane,
            Status.FAIL,
            f"every test passed but the step exited {opts.exit_code} "
            "— a flake-gate rerun, a coverage miss or a collection abort",
            advice=["The reason is in the step's own output; JUnit records no failure for it."],
            out_dir=opts.out,
        )
        return 0
    if opts.max_test_seconds is not None:
        slow = _slow_test_findings(
            cases, opts.max_test_seconds, _slow_baseline(opts.slow_baseline), opts.path_prefix
        )
        if slow:
            report(
                opts.lane,
                Status.FAIL,
                f"{len(slow)} test(s) exceeded the {opts.max_test_seconds:g}s per-test speed budget",
                findings=slow,
                advice=[
                    "Speed up the slow test (avoid sleeps, heavy app boots, or whole-repo scans in fast slices) "
                    "or move it to an integration slice."
                ],
                out_dir=opts.out,
            )
            return 1
    report(opts.lane, Status.PASS, f"{len(cases)} test(s) passed", out_dir=opts.out)
    return 0


# A conftest that fails to import aborts pytest before any report exists, so
# only its output names the file; a test module's failure lands in the JUnit.
_CONFTEST_LOAD = re.compile(r"ImportError while loading conftest '(?P<path>[^']+)'")


class Uncollectable(NamedTuple):
    """A conftest or test module the copied test tree cannot import on base."""

    file: str
    line: int
    error: str


def _unrooted(text: str, base_root: str) -> str:
    """Drop the base worktree's absolute prefix, so a message names `app/y.py`, not a temp dir."""
    if not base_root:
        return text
    # The resolved form first: on macOS `/var/...` resolves to `/private/var/...`, which contains it.
    for root in (os.path.realpath(base_root), base_root.rstrip("/")):
        text = text.replace(f"{root}/", "")
    return text


def _first_error_line(text: str) -> str:
    """Return the exception line pytest prefixes with `E`, else its first ERROR or other line."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for prefix in ("E ", "ERROR"):
        for line in lines:
            if line.startswith(prefix):
                return line.removeprefix("E ").strip()
    return lines[0] if lines else "pytest printed nothing and wrote no report"


def _uncollectable_from_log(log: str, base_root: str, path_prefix: str) -> Uncollectable:
    """Name the file and first error of a run that aborted before writing any test case."""
    text = _unrooted(Path(log).read_text(errors="replace"), base_root)
    location = _first_tree_location(text)
    if location is None:
        conftest = _CONFTEST_LOAD.search(text)
        location = (conftest["path"], 1) if conftest else ("", 0)
    file = f"{path_prefix}{location[0]}" if location[0] else ""
    return Uncollectable(file, location[1], _first_error_line(text))


def _module_file(case: JUnitCase, path_prefix: str) -> str:
    """Return the test module a collection failure is of, by its name where no frame of it was printed."""
    named = f"{path_prefix}{case.name.replace('.', '/')}.py"
    return case.file if case.file.endswith(".py") else named


def _read_regression_run(
    junit: str, log: str | None, base_root: str, path_prefix: str
) -> tuple[list[JUnitCase], list[Uncollectable]]:
    """Split one base run into the test cases it ran and the files it could not collect.

    Raises OSError for a missing report only when no log can say why.
    """
    cases: list[JUnitCase]
    try:
        cases = _read_junit(junit, path_prefix)
    except OSError:
        if log is None:
            raise
        cases = []
    blocked = [
        Uncollectable(
            _module_file(c, path_prefix), c.line, _unrooted(_first_error_line(c.detail), base_root)
        )
        for c in cases
        if c.collection_failure
    ]
    ran = [c for c in cases if not c.collection_failure]
    if not ran and not blocked and log is not None:
        blocked.append(_uncollectable_from_log(log, base_root, path_prefix))
    return ran, blocked


# A test module whose import fails on base for a name this diff adds went red
# without its fix: base cannot run it because the fix is missing. Any other
# collection error (a syntax error, a missing third-party package, a name base
# does have) proves nothing, so it stays a rejection.
class AddedImport(NamedTuple):
    """A test module that cannot import on base because the name or module it needs is this PR's."""

    item: Uncollectable
    imported: str


def _setups_ahead(cases: list[JUnitCase], imports: Imports) -> dict[str, str]:
    """Map each test whose setup needs product code base lacks and this PR adds to that code's name."""
    return {
        case.name: name
        for case in cases
        if case.errored and (name := imports.missing_in(case.detail)) is not None
    }


def cmd_regression_proof_base_support(args: list[str]) -> int:
    """Print the test files, from apps/api, that are the base's own version in its run."""
    parser = argparse.ArgumentParser(prog="verdict.py regression-proof-base-support")
    parser.add_argument("--head-repo", required=True)
    parser.add_argument("--base-repo", required=True)
    parser.add_argument("proved", nargs="+", help="the test files whose tests are proved")
    opts = parser.parse_args(args)
    api = Path(opts.head_repo, "apps", "api")
    support = {
        ".".join(path.relative_to(api).with_suffix("").parts)
        for path in (api / TESTS).rglob("*.py")
        if not path.name.startswith("test_")
    }
    proved = {".".join(Path(file).with_suffix("").parts) for file in opts.proved}
    imports = Imports(Tree(Path(opts.head_repo)), Tree(Path(opts.base_repo)))
    for module in sorted(imports.bases_own(support, proved)):
        print(f"{module.replace('.', '/')}.py")
    return 0


def cmd_regression_proof_importable(args: list[str]) -> int:
    """Print the node ids whose test module a collect-only run could import."""
    parser = argparse.ArgumentParser(prog="verdict.py regression-proof-importable")
    parser.add_argument("junit")
    parser.add_argument("ids", nargs="+")
    opts = parser.parse_args(args)
    broken = {
        f"{case.name.replace('.', '/')}.py"
        for case in _read_junit(opts.junit)
        if case.collection_failure
    }
    for node_id in opts.ids:
        if node_id.partition("::")[0] not in broken:
            print(node_id)
    return 0


def _split_added_imports(
    blocked: list[Uncollectable], imports: Imports
) -> tuple[list[Uncollectable], list[AddedImport]]:
    """Separate the test modules that need code this PR adds, so fail on base, from the rest.

    Read off the module when the error says nothing of it: its support can break on base first.
    """
    rejected: list[Uncollectable] = []
    added: list[AddedImport] = []
    for item in dict.fromkeys(blocked):
        path = Path(item.file)
        imported = None
        if path.name.startswith("test_") and TESTS in path.parts:
            module = ".".join(path.with_suffix("").parts[path.parts.index(TESTS) :])
            imported = imports.missing_in(item.error) or imports.product_behind(module)
        if imported is None:
            rejected.append(item)
        else:
            added.append(AddedImport(item, imported))
    return rejected, added


#: More than this that need the PR's own code are counted in the summary, not named.
_NAMED_IN_SUMMARY = 3

# What each way of not failing on base means, in the order a reader needs it.
REGRESSION_REJECTIONS: tuple[tuple[str, str], ...] = (
    (
        "PASS",
        "A regression test must go red without its fix. Either the fix is "
        "not needed, or the test does not exercise the bug it names.",
    ),
    (
        "SKIPPED",
        "A skip is not proof — the test never ran, so it says nothing about "
        "whether the bug exists on base. Give the run whatever the test skips "
        "for (the contract tier needs USE_REAL_SERVICES=1 plus live Postgres and "
        "Redis), or move the proof to a tier that runs here.",
    ),
    (
        "ERRORED",
        "An error is not proof: the test never reached its assertions, so it "
        "shows the harness broke, not that the bug is caught. Make it runnable "
        "against the base revision — assert on behavior rather than importing "
        "symbols the fix introduces.",
    ),
)


def _outcomes(
    cases: list[JUnitCase],
) -> tuple[dict[str, list[str]], list[str], dict[str, tuple[str, int]]]:
    """Fold each test's cases (call + teardown) into one outcome: rejections by label, the proven, and where each is."""
    failed: dict[str, bool] = defaultdict(bool)
    errored: dict[str, bool] = defaultdict(bool)
    skipped: dict[str, bool] = defaultdict(bool)
    where: dict[str, tuple[str, int]] = {}
    for case in cases:
        failed[case.name] |= case.failed
        errored[case.name] |= case.errored
        skipped[case.name] |= case.skipped
        where.setdefault(case.name, (case.file, case.line))
    # A skip is neither a failure nor an error in JUnit, so folding it into
    # "passed" is how a test that never ran got reported as "PASS on base".
    rejected = {
        "PASS": sorted(n for n in failed if not failed[n] and not errored[n] and not skipped[n]),
        "SKIPPED": sorted(n for n in failed if skipped[n] and not failed[n] and not errored[n]),
        "ERRORED": sorted(n for n in failed if errored[n] and not failed[n]),
    }
    return rejected, sorted(n for n in failed if failed[n]), where


def _blocked_verdict(blocked: list[Uncollectable]) -> tuple[list[Finding], list[str], list[str]]:
    """Return the findings, summary part and advice for the files that cannot be collected on base."""
    unique = list(dict.fromkeys(blocked))
    if not unique:
        return [], [], []
    for item in unique:
        print(f"ERROR: regression-proof — cannot run on base: {item.file}: {item.error}")
    first = unique[0]
    more = f" (+{len(unique) - 1} more)" if len(unique) > 1 else ""
    files = ", ".join(dict.fromkeys(item.file for item in unique if item.file)) or "the test tree"
    findings: list[Finding] = [
        {
            "file": item.file,
            "line": item.line,
            "message": f"cannot run on base — {item.error}",
        }
        for item in unique
    ]
    advice = (
        "The PR's test tree runs against the base's app code, so nothing under a "
        "conftest or test module that cannot import there was proven to fail. "
        f"Make {files} import only what exists on base, or guard the head-only "
        "import so collection survives on base; the test that needs it must "
        "still fail by its assertion."
    )
    return findings, [f"cannot run on base — {first.file}: {first.error}{more}"], [advice]


def _rejected_verdict(
    rejected: dict[str, list[str]], where: dict[str, tuple[str, int]]
) -> tuple[list[Finding], list[str], list[str]]:
    """Return the findings, summary parts and advice for the tests that ran on base without failing."""
    findings: list[Finding] = []
    summary: list[str] = []
    advice: list[str] = []
    for label, label_advice in REGRESSION_REJECTIONS:
        names = rejected[label]
        if not names:
            continue
        print(f"ERROR: regression-proof — {len(names)} test(s) {label} on base:")
        for name in names:
            print(f"  {name}")
        findings += [
            {
                "file": where[name][0],
                "line": where[name][1],
                "message": f"{label} on base — a regression test must go red without its fix",
            }
            for name in names
        ]
        summary.append(f"{len(names)} regression test(s) {label} on base instead of failing")
        advice.append(label_advice)
    return findings, summary, advice


def _need_added_code(
    cases: list[JUnitCase],
    blocked: list[Uncollectable],
    rejected: dict[str, list[str]],
    imports: Imports,
) -> tuple[list[Uncollectable], list[str]]:
    """Take what fails on base for want of code this PR adds out of the rejected; return what stays blocked, and a line on each."""
    blocked, added = _split_added_imports(blocked, imports)
    setups = _setups_ahead(cases, imports)
    rejected["ERRORED"] = [name for name in rejected["ERRORED"] if name not in setups]
    return blocked, [
        *(f"{a.item.file} fails on base: imports {a.imported}, which this PR adds" for a in added),
        *(
            f"{name} fails on base: its setup needs {needed}, which this PR adds"
            for name, needed in setups.items()
        ),
    ]


def cmd_regression_proof_verdict(args: list[str]) -> int:
    """Exit 0 when every regression test failed on base, 1 otherwise."""
    parser = _verdict_parser("regression-proof-verdict", default_lane="regression-proof")
    parser.add_argument("junit", nargs="*")
    parser.add_argument(
        "--run",
        nargs=2,
        action="append",
        default=[],
        metavar=("JUNIT", "LOG"),
        help="one isolated base run: its report, and the output that names a collection abort",
    )
    parser.add_argument("--base-root", default="", help="the base checkout's pytest rootdir")
    parser.add_argument("--head-repo", default="", help="the PR checkout's repo root")
    parser.add_argument("--base-repo", default="", help="the base checkout's repo root")
    opts = parser.parse_args(args)
    runs: list[tuple[str, str | None]] = [(j, None) for j in opts.junit]
    runs += [(junit, log) for junit, log in opts.run]
    if not runs:
        parser.error("give at least one JUnit report or --run")

    cases: list[JUnitCase] = []
    blocked: list[Uncollectable] = []
    for junit, log in runs:
        try:
            ran, unrunnable = _read_regression_run(junit, log, opts.base_root, opts.path_prefix)
        except OSError as exc:
            report(
                opts.lane,
                Status.ERROR,
                f"cannot read the JUnit report: {exc}",
                advice=[
                    "The base run wrote no report — check the step above for why pytest never ran."
                ],
                out_dir=opts.out,
            )
            return 1
        cases += ran
        blocked += unrunnable

    rejected, proven, where = _outcomes(cases)
    if not cases and not blocked:
        report(
            opts.lane,
            Status.ERROR,
            "the JUnit report lists no tests at all — the run did not execute",
            advice=["A run that executed nothing is a failure, not a pass. Check the step above."],
            out_dir=opts.out,
        )
        return 1

    # Every outcome in one verdict: an unimportable file must not hide what its
    # siblings proved or failed to prove.
    accepted: list[str] = []
    if opts.head_repo and opts.base_repo:
        imports = Imports(Tree(Path(opts.head_repo)), Tree(Path(opts.base_repo)))
        blocked, accepted = _need_added_code(cases, blocked, rejected, imports)
    findings, summary, advice = _blocked_verdict(blocked)
    more_findings, more_summary, more_advice = _rejected_verdict(rejected, where)
    findings, summary, advice = (
        findings + more_findings,
        summary + more_summary,
        advice + more_advice,
    )

    print(f"regression-proof: {len(proven)} regression test(s) fail on base as required")
    for name in proven:
        print(f"  FAILED {name}")
    for line in accepted:
        print(f"  {line}")
    if len(accepted) > _NAMED_IN_SUMMARY:
        accepted = [f"{len(accepted)} more fail on base: each needs code this PR adds"]
    if findings:
        report(
            opts.lane,
            Status.FAIL,
            "; ".join(summary),
            findings=findings,
            advice=advice,
            out_dir=opts.out,
        )
        return 1
    report(
        opts.lane,
        Status.PASS,
        "; ".join(
            [
                *([f"{len(proven)} regression test(s) fail on base as required"] if proven else []),
                *accepted,
            ]
        ),
        out_dir=opts.out,
    )
    return 0


# ---------------------------------------------------------------------------
# check
#
# A tool's output, read back as findings (lib/output_findings.py). `check` is
# the shell a check step runs under, so a red check writes its own verdict the
# moment it fails, whatever the tool printed; post-statuses does the same for
# each failed nx task from its output.
# ---------------------------------------------------------------------------


def _default_check_lane() -> str:
    """`<job>/<step id>` — what a check step's verdict is called when nothing says otherwise."""
    job, step = os.environ.get("GITHUB_JOB", ""), os.environ.get("GITHUB_ACTION", "")
    return f"{job}/{step}" if job and step else ""


def _run_teeing(command: list[str]) -> tuple[int, str]:
    """Run ``command``, streaming its merged output to ours, and return (exit code, output)."""
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        assert child.stdout is not None
        captured: list[bytes] = []
        for chunk in iter(child.stdout.readline, b""):
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
            captured.append(chunk)
        return child.wait(), b"".join(captured).decode("utf-8", "replace")


def cmd_check(args: list[str]) -> int:
    """Run one check; when it fails, write its verdict from what it printed and exit with its code.

    A workflow step uses this as its shell (`shell: python3 scripts/ci/verdict.py
    check -- bash -e {0}`), so the step body is unchanged. A check that wrote its
    own verdict keeps it; a passing check writes nothing (the job's rollup says so).
    """
    parser = _verdict_parser("check", default_lane=_default_check_lane())
    parser.add_argument("--fallback", help="file to pin a location-less result to")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    opts = parser.parse_args(args)
    command = opts.command[1:] if opts.command[:1] == ["--"] else opts.command
    if not command:
        parser.error("give the check's command after --")
    if not opts.lane:
        parser.error("--lane is required outside a workflow step (no GITHUB_JOB/GITHUB_ACTION)")

    rc, output = _run_teeing(command)
    if rc == 0:
        return 0
    flag_pending_upload()
    if not lane_already_reported(opts.lane, opts.out):
        findings = output_findings.read(
            output, fallback=opts.fallback, path_prefix=opts.path_prefix
        )
        report_failed_check(opts.lane, rc, output, findings, opts.out)
    return rc


def report_failed_check(
    lane: str, rc: int, output: str, findings: list[Finding], out: Path
) -> None:
    """Write and announce a failed check's verdict from the findings read out of what it printed."""
    located = sum(1 for f in findings if f["file"])
    check = lane.rsplit("/", 1)[-1]
    summary = (
        f"{check}: {len(findings)} finding(s) (exit {rc})"
        if located
        else f"{check} failed (exit {rc}); its output names no file:line — its first error lines are attached"
    )
    # Written and announced here rather than through `report`: the tool already
    # annotated the locations it printed as `::error`, and those are not repeated.
    doc: VerdictDoc = {
        "lane": lane,
        "status": str(Status.FAIL),
        "summary": summary,
        "findings": findings,
        "advice": [],
    }
    write_verdict(doc, out)
    announce(doc, annotated=frozenset(output_findings.annotated_locations(output)))


def _obj(value: object) -> Json:
    return cast("Json", value) if isinstance(value, dict) else {}


def _objs(value: object) -> list[Json]:
    if not isinstance(value, list):
        return []
    return [cast("Json", item) for item in cast("list[object]", value) if isinstance(item, dict)]


def _sarif_findings(doc: Json) -> list[Finding]:
    """One finding per SARIF result, at its first physical location."""
    findings: list[Finding] = []
    for run in _objs(doc.get("runs")):
        for result in _objs(run.get("results")):
            locations = _objs(result.get("locations"))
            physical = _obj(locations[0].get("physicalLocation")) if locations else {}
            uri = str(_obj(physical.get("artifactLocation")).get("uri") or "")
            line = _obj(physical.get("region")).get("startLine")
            message = _obj(result.get("message")).get("text") or ""
            findings.append(
                {
                    "file": uri,
                    "line": (line if isinstance(line, int) else 1) if uri else 0,
                    "message": f"{result.get('ruleId') or '?'}: {message}",
                }
            )
    return findings


def cmd_sarif(args: list[str]) -> int:
    """Write a failed scanner step's verdict from the SARIF report it wrote (gitleaks, semgrep)."""
    parser = _verdict_parser("sarif", default_lane="")
    parser.add_argument("report", type=Path)
    opts = parser.parse_args(args)
    if not opts.lane:
        parser.error("--lane is required")
    if not opts.report.is_file():
        report(
            opts.lane,
            Status.ERROR,
            f"the scanner failed and wrote no SARIF report at {opts.report}",
            advice=["It died before scanning — its own step output says why."],
            out_dir=opts.out,
        )
        return 0
    findings = _sarif_findings(json.loads(opts.report.read_text()))
    if findings:
        report(
            opts.lane,
            Status.FAIL,
            f"{len(findings)} finding(s) in {opts.report.name}",
            findings=findings,
            out_dir=opts.out,
        )
    else:
        report(
            opts.lane,
            Status.ERROR,
            f"the scanner failed but {opts.report.name} lists no result",
            advice=["Its own step output says why it exited non-zero."],
            out_dir=opts.out,
        )
    return 0


# ---------------------------------------------------------------------------
# post-statuses
#
# The checks list names jobs, and a grouped job carries a dozen checks: a red
# lint-node says nothing about WHICH of biome, knip or tsc broke. Each check that
# did not pass — an nx target whose metadata.ci names this job and a `check` — is
# posted as its own commit status, `ci / <area> / <check>`, linked to the job
# that ran it, the moment it fails. A check that passed, was reused or had nothing
# to check posts nothing: those were 99% of 169k statuses in 30 days, and the one
# reader of a pass, reuse-plan, reads the job's own record (`--record`) instead.
# Its outcome is its tasks' results from `runner.py run-job`, or its step's
# outcome for a check an action runs. The same step is the job's verdict: it
# fails when any check did. A fork's token cannot write statuses (--no-post),
# and anywhere else a status that does not land fails the step loudly.
# ---------------------------------------------------------------------------

STATUS_CONTEXT_PREFIX = "ci / "
STATUS_AREA_SEPARATOR = " / "


def check_areas() -> dict[str, str]:
    """Each posting check's area, read from its nx target's metadata."""
    return {
        check.check: check.area
        for check in nx_affected.checks().values()
        if check.check and check.area
    }


def status_context(check: str, area: str) -> str:
    return f"{STATUS_CONTEXT_PREFIX}{area}{STATUS_AREA_SEPARATOR}{check}"


# The outcomes that pass: the checks with no other outcome post no status.
PASSING_OUTCOMES = frozenset({"success", "skipped"})
# A check's outcome that did not pass -> (commit status state, description).
OUTCOME_STATUS: dict[str, tuple[str, str]] = {
    "failure": ("failure", "failed — open the job's log for this check"),
    "cancelled": ("error", "cancelled before it finished"),
}
_UNKNOWN_OUTCOME = ("error", "reported no outcome")
# What the job's record says of each check, for reuse-plan on the PR's next push.
CHECKS_ARTIFACT_PREFIX = "ci-checks-"
CHECKS_RECORD = "ci-checks.json"
PROVEN_OUTCOMES = frozenset({"passed", "reused"})


def recorded_outcome(name: str, outcome: str, reused: dict[str, str]) -> str:
    """Name a check's outcome the way the job's record keeps it."""
    if outcome == "skipped":
        return "reused" if name in reused else "skipped"
    return {"success": "passed", "failure": "failed"}.get(outcome, "error")


def job_outcomes(
    job: str, planned: set[str], results: dict[str, str], steps: dict[str, str]
) -> dict[str, str]:
    """Each check of `job` and its outcome: its tasks' nx results rolled up, or its step's.

    A planned task nx has no result for did not run, which is a failure, never a skip.
    """
    tasks_of: dict[str, list[nx_affected.Check]] = {}
    for check in nx_affected.checks().values():
        if check.job == job and check.check:
            tasks_of.setdefault(check.check, []).append(check)
    outcomes: dict[str, str] = {}
    for name, parts in sorted(tasks_of.items()):
        if parts[0].runner != "nx":
            outcomes[name] = steps.get(name, "skipped")
            continue
        due = [part.task for part in parts if part.task in planned]
        if not due:
            outcomes[name] = "skipped"
        elif all(results.get(task) in nx_affected.PASSED for task in due):
            outcomes[name] = "success"
        else:
            outcomes[name] = "failure"
    return outcomes


def job_url(repo: str, run_id: int, job_id: int) -> str:
    """Link to one job of a run; job_id is the job's check-run id (`job.check_run_id`)."""
    server = os.environ.get("GITHUB_SERVER_URL") or "https://github.com"
    return f"{server}/{repo}/actions/runs/{run_id}/job/{job_id}"


def _one_line(finding: Finding) -> str:
    if not finding["file"]:
        # No location: the attached output's last line is where a tool states its conclusion.
        lines = [
            line
            for line in (finding.get("detail") or finding["message"]).splitlines()
            if line.strip()
        ]
        return " ".join((lines[-1] if lines else finding["message"]).split())
    message = " ".join(finding["message"].split())
    # Most tools' lines already open with their location; a bare message gets one.
    if finding["file"] in message:
        return message
    return f"{finding['file']}:{finding['line']} {message}"


def _status_fields(
    name: str, area: str, outcome: str, url: str, finding: str | None
) -> dict[str, str]:
    state, description = OUTCOME_STATUS.get(outcome, _UNKNOWN_OUTCOME)
    if outcome == "failure" and finding:
        description = f"failed — {finding}"
    return {
        "state": state,
        "context": status_context(name, area),
        "description": description[:STATUS_DESCRIPTION_LIMIT],
        "target_url": url,
    }


STATUS_READ_BACKS = 3
# A recorded status is matched on these; GitHub may normalise the description it stores.
STATUS_IDENTITY = ("context", "state", "target_url")


def _unrecorded(gh: GitHub, repo: str, sha: str, pending: list[dict[str, str]]) -> list[str]:
    """Contexts GitHub answered 5xx to and never recorded; it can write a status, then 500."""
    for attempt in range(1, STATUS_READ_BACKS + 1):
        if not pending:
            break
        time.sleep(gh.backoff * attempt)
        try:
            recorded = gh.get_list(f"repos/{repo}/commits/{sha}/statuses?per_page=100")
        except GitHubError as err:
            print(f"  read-back {attempt}/{STATUS_READ_BACKS} failed: {err}")
            continue
        seen = {tuple(status.get(key) for key in STATUS_IDENTITY) for status in recorded}
        pending = [f for f in pending if tuple(f[key] for key in STATUS_IDENTITY) not in seen]
    return [fields["context"] for fields in pending]


def _post(
    gh: GitHub,
    opts: argparse.Namespace,
    outcomes: dict[str, str],
    findings: dict[str, str],
) -> bool:
    """Post one status per check; False when any did not land."""
    url = job_url(opts.repo, opts.run_id, opts.job_id)
    areas = check_areas()
    endpoint = f"repos/{opts.repo}/statuses/{opts.sha}"
    lost: list[str] = []
    unknown: list[dict[str, str]] = []
    for name, outcome in outcomes.items():
        fields = _status_fields(name, areas[name], outcome, url, findings.get(name))
        try:
            gh.post(endpoint, fields)
        except GitHubError as err:
            print(f"  {fields['context']:<28} not posted: {err}")
            # No status code or a 5xx leaves the write's fate unknown; anything else was refused.
            if err.status is None or err.status >= 500:
                unknown.append(fields)
            else:
                lost.append(fields["context"])
            continue
        print(f"  {fields['context']:<28} {fields['state']:<8} {fields['description']}")
    missing = _unrecorded(gh, opts.repo, opts.sha, unknown)
    for fields in unknown:
        if fields["context"] not in missing:
            print(f"  {fields['context']:<28} {fields['state']:<8} recorded despite the error")
    lost += missing
    if lost:
        print(f"::error::post-statuses: {len(lost)} status(es) never landed: {', '.join(lost)}")
    return not lost


def _report_failed_tasks(
    job: str,
    planned: set[str],
    raw: dict[str, nx_affected.TaskResult],
    known: dict[str, nx_affected.Check],
) -> dict[str, str]:
    """Write each failed task's verdict; return each failed check's first finding.

    The PR's checks list shows that finding before the job's verdict uploads.
    """
    first_findings: dict[str, str] = {}
    for task in sorted(planned):
        result = raw.get(task)
        if not result or result["status"] in nx_affected.PASSED:
            continue
        check = known[task]
        lane = f"{job}/{check.check}"
        findings = output_findings.read(
            result["output"],
            fallback=check.fallback,
            path_prefix=f"{check.cwd}/" if check.cwd else "",
        )
        if findings:
            first_findings.setdefault(str(check.check), _one_line(findings[0]))
        if not lane_already_reported(lane, default_out_dir()):
            report_failed_check(lane, result["code"], result["output"], findings, default_out_dir())
    return first_findings


def cmd_post_statuses(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="verdict.py post-statuses")
    parser.add_argument("--job", required=True, help="the ci.yml job whose checks these are")
    parser.add_argument(
        "--results", type=Path, required=True, help="runner.py run-job's task results"
    )
    parser.add_argument(
        "--step", action="append", default=[], metavar="check=outcome",
        help="the outcome of a check a workflow step ran (an action, not an nx task)",
    )  # fmt: skip
    parser.add_argument(
        "--job-tasks", default="{}", help="JSON {job: [task]} from detect: what this job had to run"
    )
    parser.add_argument("--reused", default="{}", help="JSON {check: note} from `reuse-plan`")
    parser.add_argument(
        "--check", help="post just this finished check now (run-job); the job's verdict waits"
    )
    parser.add_argument(
        "--no-post", action="store_true", help="a fork's token cannot write statuses"
    )
    parser.add_argument(
        "--record", type=Path, help=f"write each check's outcome here ({CHECKS_RECORD})"
    )
    parser.add_argument("--repo")
    parser.add_argument(
        "--sha", help="the PR HEAD sha (a pull_request run's github.sha is the merge)"
    )
    parser.add_argument("--run-id", type=int)
    parser.add_argument(
        "--job-id",
        type=int,
        help="this job's check-run id (`job.check_run_id`): what statuses link to",
    )
    opts = parser.parse_args(args)
    reused = cast("dict[str, str]", json.loads(opts.reused or "{}"))
    raw = cast(
        "dict[str, nx_affected.TaskResult]",
        json.loads(opts.results.read_text()) if opts.results.is_file() else {},
    )
    results = {task: result["status"] for task, result in raw.items()}
    steps = dict(pair.split("=", 1) for pair in opts.step)
    known = nx_affected.checks()
    planned = {
        task
        for task in json.loads(opts.job_tasks or "{}").get(opts.job, [])
        if known[task].check not in reused
    }
    outcomes = job_outcomes(opts.job, planned, results, steps)
    if opts.check:
        planned = {task for task in planned if known[task].check == opts.check}
    first_findings = _report_failed_tasks(opts.job, planned, raw, known)

    # Checks run-job already posted as they finished; their state cannot change since.
    posted_file = opts.results.with_suffix(".posted")
    posted = set(posted_file.read_text().split()) if posted_file.is_file() else set()
    to_post = {
        name: outcome
        for name, outcome in outcomes.items()
        if outcome not in PASSING_OUTCOMES
        and (name == opts.check if opts.check else name not in posted)
    }
    landed = True
    if to_post and not opts.no_post:
        if not (opts.repo and opts.sha and opts.run_id and opts.job_id):
            parser.error("--repo, --sha, --run-id and --job-id are required to post")
        landed = _post(GitHub.from_env(), opts, to_post, first_findings)
    if opts.check:
        if to_post and landed and not opts.no_post:
            with posted_file.open("a") as handle:
                handle.write(f"{opts.check}\n")
        return 0

    if opts.record:
        checks = {
            name: recorded_outcome(name, outcome, reused) for name, outcome in outcomes.items()
        }
        durations = {
            task: round(float(result["seconds"]), 2)
            for task, result in raw.items()
            if isinstance(result.get("seconds"), int | float)
        }
        payload: dict[str, object] = {"job": opts.job, "checks": checks}
        if durations:
            payload["durations"] = durations
        opts.record.write_text(json.dumps(payload, indent=2) + "\n")
    failed = [name for name, outcome in outcomes.items() if outcome not in PASSING_OUTCOMES]
    for name, outcome in outcomes.items():
        label = f"reused — {reused[name]}" if outcome == "skipped" and name in reused else outcome
        print(f"  {name + ':':<24} {label}")
    if failed:
        report(
            opts.job,
            Status.FAIL,
            f"{len(failed)} of {len(outcomes)} check(s) did not pass: {', '.join(failed)}",
            advice=[f"Open the job's log for {name}." for name in failed],
        )
        return 1
    ran = sum(outcome == "success" for outcome in outcomes.values())
    report(
        opts.job,
        Status.PASS,
        f"{ran} of {len(outcomes)} check(s) ran and passed; the rest had nothing to check or were reused",
    )
    return 0 if landed else 1


# ---------------------------------------------------------------------------
# reuse-plan
#
# A push used to re-run every check its PR touched against the base, even when
# the push changed nothing a check reads: the last commit on #1307 touched four
# Python files and still rebuilt the web app, re-ran knip, jscpd and the TS
# checks. A check's last PASS on this PR still holds when nx would not select
# its nx task (metadata.ci names the check) for what changed between that pass's head and
# this one, head and base both: the same answer detect gates the check on, so a
# file the check reads, its config and the CI harness all rerun it. `detect`
# computes the plan, run-job skips each reused task, and post-statuses reads
# the skip as a pass. Anything unreadable means no reuse: the only safe
# direction here is running more.
#
# A pass is read from the record each grouped job's `post-statuses` writes and
# uploads as `ci-checks-<job>`, never from the job API: a `continue-on-error`
# step that FAILED reports conclusion `success` there, so a red check read as an
# anchor. The artifact belongs to the run that wrote it, which is how the plan
# finds the base tip that run recorded.
# ---------------------------------------------------------------------------

REUSE_LOOKBACK_RUNS = 30
# The annotation each run's plan leaves on its `detect` job naming the base tip
# it validated, so a later run can diff base movement too: a pull_request run
# checks the MERGE of head and base, and the base moves between pushes.
VALIDATED_BASE_TITLE = "reuse-plan base"
DETECT_JOB = "detect"


def _check_tasks(event: str | None = None) -> dict[str, list[str]]:
    """Map each reusable check to the nx tasks that decide it; a check marked reuse: false always runs."""
    tasks: dict[str, list[str]] = {}
    for check in nx_affected.checks().values():
        if not (check.check and check.reuse and check.runner == "nx"):
            continue
        # Only wait on checks that can actually run on this event; otherwise len(anchors) == len(wanted)
        # is unreachable and _reuse_anchors scans every historical run on the branch.
        if event is not None and not check.runs_on(event, None):
            continue
        tasks.setdefault(check.check, []).append(check.task)
    return tasks


def _affected_tasks(changed: list[str]) -> dict[str, list[dict[str, str]]]:
    """Return the nx tasks a set of changed files reaches, each with why."""
    return nx_affected.select(["--stdin"], "\n".join(changed)).tasks if changed else {}


def _changed_between(anchor: str, head: str) -> list[str] | None:
    """Paths changed from anchor to head, or None when either commit is not in the checkout."""
    proc = subprocess.run(
        ["git", "diff", "--name-only", f"{anchor}..{head}"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    if proc.returncode != 0:
        print(f"  git diff {anchor[:12]}..{head[:12]} failed: {proc.stderr.strip()}")
        return None
    return [line for line in proc.stdout.splitlines() if line]


def _validated_base(head_sha: str) -> str | None:
    """Return the base tip this pull_request checkout merged the head into, or None when HEAD is not that merge."""
    proc = subprocess.run(
        ["git", "rev-list", "--parents", "-n", "1", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    commits = proc.stdout.split()
    if proc.returncode != 0 or len(commits) != 3 or head_sha not in commits[1:]:
        return None
    return next(parent for parent in commits[1:] if parent != head_sha)


def _recorded_base(gh: GitHub, job: Json, title: str = VALIDATED_BASE_TITLE) -> str | None:
    """Return the base tip an earlier run's plan annotated on its detect job, if it left one."""
    url = text_of(job, "check_run_url")
    if "api.github.com/" not in url:
        return None
    for note in gh.get_list(f"{url.split('api.github.com/', 1)[1]}/annotations"):
        if note.get("title") == title:
            return str(note.get("message", "")).strip() or None
    return None


def _proven_checks(gh: GitHub, repo: str, run_id: int) -> set[str]:
    """Return the checks run `run_id`'s grouped jobs recorded as passed, or reused from a pass."""
    artifacts = [
        artifact
        for artifact in gh.collect(
            f"repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100", "artifacts"
        )
        if text_of(artifact, "name").startswith(CHECKS_ARTIFACT_PREFIX)
        and not artifact.get("expired")
    ]
    if not artifacts:
        return set()

    def _read_artifact(artifact: Json) -> set[str]:
        archive = gh.get_bytes(
            f"repos/{repo}/actions/artifacts/{field_of(artifact, 'id', int)}/zip"
        )
        try:
            with zipfile.ZipFile(io.BytesIO(archive)) as unzipped:
                record = json.loads(unzipped.read(CHECKS_RECORD))
        except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as err:
            raise GitHubError(
                f"run {run_id}'s {text_of(artifact, 'name')} is unreadable: {err}"
            ) from err
        checks = record.get("checks") if isinstance(record, dict) else None
        if not isinstance(checks, dict):
            raise GitHubError(f"run {run_id}'s {text_of(artifact, 'name')} holds no checks")
        return {str(name) for name, outcome in checks.items() if outcome in PROVEN_OUTCOMES}

    proven: set[str] = set()
    with ThreadPoolExecutor(max_workers=min(6, len(artifacts))) as pool:
        for names in pool.map(_read_artifact, artifacts):
            proven |= names
    return proven


class _Anchor(NamedTuple):
    run_id: int
    head_sha: str
    base_sha: str


class _PrRuns(NamedTuple):
    """Which runs to read: this PR's earlier runs of one workflow, against one base branch."""

    repo: str
    workflow: str
    branch: str
    base: str
    run_id: int


def _run_jobs(gh: GitHub, repo: str, run_id: int) -> list[Json]:
    return gh.collect(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", "jobs")


def _base_refs(run: Json) -> set[object]:
    return {
        base.get("ref")
        for entry in records(run, "pull_requests")
        if isinstance(base := entry.get("base"), dict)
    }


def _reuse_anchors(gh: GitHub, pr: _PrRuns, wanted: set[str]) -> dict[str, _Anchor]:
    """Each check's newest earlier PASS on this PR (same base branch, recorded base tip)."""
    listing = gh.get(
        f"repos/{pr.repo}/actions/workflows/{pr.workflow}/runs"
        f"?branch={pr.branch}&event=pull_request&per_page={REUSE_LOOKBACK_RUNS}"
    )
    anchors: dict[str, _Anchor] = {}
    for run in records(listing, "workflow_runs"):
        run_id = field_of(run, "id", int)
        if run_id == pr.run_id or run.get("status") != "completed":
            continue
        # A fork's run writes its own ci-checks record, and its branch can share this one's name.
        if not ran_from(run, pr.repo):
            continue
        if pr.base not in _base_refs(run):
            continue
        head_sha = field_of(run, "head_sha", str)
        passed = (_proven_checks(gh, pr.repo, run_id) & wanted) - set(anchors)
        if not passed:
            continue
        detect = next(
            (job for job in _run_jobs(gh, pr.repo, run_id) if job.get("name") == DETECT_JOB), None
        )
        recorded = _recorded_base(gh, detect) if detect else None
        if recorded:
            for check in passed:
                anchors[check] = _Anchor(run_id, head_sha, recorded)
        if len(anchors) == len(wanted):
            break
    return anchors


def _reuse_note(
    check: str,
    tasks: list[str],
    anchor: _Anchor | None,
    affected: dict[tuple[str, str], dict[str, list[dict[str, str]]] | None],
) -> str | None:
    """Return why `check` is reused, or None (printing why it runs)."""
    if anchor is None:
        print(f"  {check + ':':<28} runs — no earlier pass on this PR")
        return None
    reached = affected[(anchor.head_sha, anchor.base_sha)]
    if reached is None:
        print(f"  {check + ':':<28} runs — run {anchor.run_id}'s commits are not in the checkout")
        return None
    hit = next((task for task in tasks if task in reached), None)
    if hit:
        why = reached[hit][0]
        print(
            f"  {check + ':':<28} runs — {why.get('file') or why['kind']} changed since run {anchor.run_id}"
        )
        return None
    note = (
        f"passed at {anchor.head_sha[:12]} in run {anchor.run_id}; nothing it reads changed since"
    )
    print(f"  {check + ':':<28} REUSED — {note}")
    return note


def _affected_since(
    anchors: dict[str, _Anchor], head_sha: str, current_base: str
) -> dict[tuple[str, str], dict[str, list[dict[str, str]]] | None]:
    """Ask nx once per anchor what changed since it, on the head and the base; None when undiffable."""
    keys = list(dict.fromkeys((a.head_sha, a.base_sha) for a in anchors.values()))
    if not keys:
        return {}

    def _compute(
        key: tuple[str, str],
    ) -> tuple[tuple[str, str], dict[str, list[dict[str, str]]] | None]:
        anchor_head, anchor_base = key
        head_changes = _changed_between(anchor_head, head_sha)
        base_changes = _changed_between(anchor_base, current_base)
        result = (
            None
            if head_changes is None or base_changes is None
            else _affected_tasks(sorted(set(head_changes + base_changes)))
        )
        return key, result

    if len(keys) == 1:
        k, v = _compute(keys[0])
        return {k: v}
    with ThreadPoolExecutor(max_workers=min(4, len(keys))) as pool:
        return dict(pool.map(_compute, keys))


def _plan_reused_checks(opts: argparse.Namespace, current_base: str) -> dict[str, str]:
    """Compute {check: note} for PR checks whose inputs have not changed since their last pass."""
    tasks = _check_tasks(opts.event)
    if opts.affected_tasks_file:
        affected_names = set(json.loads(Path(opts.affected_tasks_file).read_text()))
        tasks = {
            check: check_tasks
            for check, check_tasks in tasks.items()
            if any(task in affected_names for task in check_tasks)
        }
    if not tasks:
        return {}
    try:
        anchors = _reuse_anchors(
            GitHub.from_env(),
            _PrRuns(opts.repo, opts.workflow, opts.branch, opts.base, opts.run_id),
            set(tasks),
        )
    except GitHubError as err:
        # Unreadable means no proof of an earlier pass; running more is the safe side.
        print(f"reuse-plan: earlier runs are unreadable ({err}) — every check runs")
        anchors = {}
    affected = _affected_since(anchors, opts.head_sha, current_base)
    reused: dict[str, str] = {}
    for check in sorted(tasks):
        note = _reuse_note(check, tasks[check], anchors.get(check), affected)
        if note:
            reused[check] = note
    return reused


def _write_reuse_outputs(opts: argparse.Namespace, reused: dict[str, str]) -> None:
    if opts.record_reused and reused:
        target = Path(opts.record_reused)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"checks": dict.fromkeys(sorted(reused), "reused")}, indent=2) + "\n"
        )
    outputs = os.environ.get("GITHUB_OUTPUT")
    if outputs:
        with Path(outputs).open("a") as handle:
            handle.write(f"reused={json.dumps(reused)}\n")
            if opts.job_tasks and reused:
                pruned = nx_affected.omit_reused_jobs({"job_tasks": opts.job_tasks}, reused)
                handle.write(f"jobs={pruned['jobs']}\n")
                handle.write(f"job_tasks={pruned['job_tasks']}\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary and reused:
        rows = "\n".join(f"| `{check}` | {note} |" for check, note in sorted(reused.items()))
        with Path(summary).open("a") as handle:
            handle.write(f"### Reused checks\n\n| check | why |\n| --- | --- |\n{rows}\n")


def cmd_reuse_plan(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="verdict.py reuse-plan")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--workflow", required=True, help="the workflow file name, e.g. ci.yml")
    parser.add_argument("--branch", required=True, help="the PR head branch")
    parser.add_argument(
        "--base", required=True, help="the PR base branch this run validates against"
    )
    parser.add_argument(
        "--head-sha", required=True, help="the PR HEAD sha (github.sha is the merge commit)"
    )
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--run-attempt", type=int, default=1, help="a manual re-run reuses nothing")
    parser.add_argument("--event", required=True)
    parser.add_argument(
        "--record-reused",
        help="optional path to write {check: 'reused'} so detect preserves anchors for omitted jobs",
    )
    parser.add_argument(
        "--affected-tasks-file",
        help="optional task-files.json from detect; narrows GitHub lookback to checks this PR affects",
    )
    parser.add_argument(
        "--job-tasks",
        help="optional JSON {job: [tasks]} from affected; emits pruned jobs and job_tasks to GITHUB_OUTPUT",
    )
    opts = parser.parse_args(args)

    reused: dict[str, str] = {}
    current_base = _validated_base(opts.head_sha) if opts.event == "pull_request" else None
    if current_base:
        print(f"::notice title={VALIDATED_BASE_TITLE}::{current_base}")
    if current_base is None or opts.run_attempt > 1:
        print(
            f"reuse-plan: {opts.event} attempt {opts.run_attempt}, validated base "
            f"{current_base or 'unknown'} — every check runs"
        )
    else:
        reused = _plan_reused_checks(opts, current_base)

    _write_reuse_outputs(opts, reused)
    print(f"reuse-plan: {len(reused)} check(s) reused")
    return 0


# A manual run reuses whole jobs, not checks: it starts up to 40 of them, and each branch ran
# the full set 2.5 times on average (2026-12-23), mostly repeating jobs nothing had touched.
MANUAL_LOOKBACK_RUNS = 10


def _job_of(row: Json) -> str:
    """Return the ci.yml job a run's row belongs to: `web-build / cf-build`, `test-python (unit-a)`."""
    return text_of(row, "name").partition(" ")[0]


def _job_outcomes(rows: list[Json]) -> dict[str, bool]:
    """Say for each job that ran to an end whether every one of its rows passed."""
    outcomes: dict[str, bool] = {}
    for row in rows:
        conclusion = row.get("conclusion")
        if conclusion in ("skipped", "cancelled", None):
            continue
        job = _job_of(row)
        outcomes[job] = outcomes.get(job, True) and conclusion == "success"
    unfinished = {_job_of(row) for row in rows if row.get("conclusion") in ("cancelled", None)}
    return {job: passed for job, passed in outcomes.items() if not passed or job not in unfinished}


def _manual_anchors(gh: GitHub, runs: _PrRuns, wanted: set[str]) -> dict[str, _Anchor]:
    """Return the run each job last ended in, for the jobs that passed there against this base."""
    listing = gh.get(
        f"repos/{runs.repo}/actions/workflows/{runs.workflow}/runs"
        f"?branch={urllib.parse.quote(runs.branch, safe='')}&event=workflow_dispatch"
        f"&status=completed&per_page={MANUAL_LOOKBACK_RUNS}"
    )
    anchors: dict[str, _Anchor] = {}
    decided: set[str] = set()
    for run in records(listing, "workflow_runs"):
        run_id = field_of(run, "id", int)
        if run_id == runs.run_id or decided == wanted:
            continue
        rows = _run_jobs(gh, runs.repo, run_id)
        outcomes = {job: ok for job, ok in _job_outcomes(rows).items() if job in wanted - decided}
        if not outcomes:
            continue
        # Decided even with no base recorded: an older pass never outranks a newer failure.
        decided |= set(outcomes)
        detect = next((row for row in rows if row.get("name") == DETECT_JOB), None)
        recorded = _recorded_base(gh, detect, _manual_title(runs.base)) if detect else None
        if recorded:
            anchor = _Anchor(run_id, field_of(run, "head_sha", str), recorded)
            anchors |= {job: anchor for job, passed in outcomes.items() if passed}
    return anchors


def _manual_title(base: str) -> str:
    return f"{VALIDATED_BASE_TITLE} {base}"


def cmd_passed_jobs(args: list[str]) -> int:
    """Name the jobs this branch's earlier manual runs passed and nothing changed since."""
    parser = argparse.ArgumentParser(prog="verdict.py passed-jobs")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--workflow", required=True)
    parser.add_argument("--branch", required=True)
    parser.add_argument("--base", required=True, help="the branch this run compares with")
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--run-attempt", type=int, default=1, help="a manual re-run reuses nothing")
    opts = parser.parse_args(args)

    head = _git_line("rev-parse", "HEAD")
    base = _git_line("merge-base", "HEAD", f"origin/{opts.base}")
    print(f"::notice title={_manual_title(opts.base)}::{base}")
    tasks: dict[str, list[str]] = {}
    always: set[str] = set()
    for check in nx_affected.checks().values():
        tasks.setdefault(check.job, []).append(check.task)
        if not check.reuse:
            always.add(check.job)
    passed: dict[str, _Anchor] = {}
    if opts.run_attempt == 1:
        runs = _PrRuns(opts.repo, opts.workflow, opts.branch, opts.base, opts.run_id)
        try:
            anchors = _manual_anchors(GitHub.from_env(), runs, set(tasks) - always)
        except GitHubError as err:
            # Unreadable means no proof of an earlier pass; running more is the safe side.
            print(f"::warning::passed-jobs: earlier runs are unreadable ({err}): every job runs")
            anchors = {}
        reached = _affected_since(anchors, head, base)
        for job, anchor in sorted(anchors.items()):
            changed = reached[(anchor.head_sha, anchor.base_sha)]
            if changed is not None and not any(task in changed for task in tasks[job]):
                passed[job] = anchor
    for job, anchor in passed.items():
        print(f"  {job}: passed in run {anchor.run_id}, and nothing it reads changed since")
    outputs = os.environ.get("GITHUB_OUTPUT")
    if outputs:
        with Path(outputs).open("a") as handle:
            handle.write(f"passed_jobs={json.dumps(sorted(passed))}\n")
    print(f"passed-jobs: {len(passed)} job(s) not started again")
    return 0


def _git_line(*args: str) -> str:
    out: str = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True, cwd=REPO_ROOT
    ).stdout
    return out.strip()


# ---------------------------------------------------------------------------
# queue-verified — a master push of a commit the merge queue already passed.
#
# GitHub fast-forwards master to the group commit it tested, so the push run
# checks the same SHA a second time. A `merge_group` run of this workflow whose
# quality-gate passed on that SHA is the verdict this run reuses; anything less proves
# nothing and the run takes the full tier. The gate, not the run: the queue merges on the
# gate, while a job the gate does not wait for (browser, desktop) can still be running. gitea-mq squash-merges each PR of a tested batch
# through GitHub instead, so master gets new commits whose tree is the batch's:
# a green batch run whose head tree equals this commit's tree is that verdict.
# ---------------------------------------------------------------------------

QUEUE_EVENT = "merge_group"
# gitea-mq tests a batch on a gitea-mq/ branch (a push run) and fast-forwards
# master to that same SHA, so a green push run there is the queue's verdict.
QUEUE_BRANCH_PREFIX = "gitea-mq/"


def _is_queue_run(run: Json) -> bool:
    event = run.get("event")
    branch = run.get("head_branch")
    return event == QUEUE_EVENT or (
        event == "push" and isinstance(branch, str) and branch.startswith(QUEUE_BRANCH_PREFIX)
    )


def _trusted_queue_run(run: Json, repo: str) -> bool:
    return _is_queue_run(run) and ran_from(run, repo)


def _gate_passed(gh: GitHub, repo: str, run: Json) -> bool:
    return run.get("conclusion") == "success" or any(
        job.get("name") == GATE_LANE and job.get("conclusion") == "success"
        for job in _run_jobs(gh, repo, field_of(run, "id", int))
    )


def _queue_pass(gh: GitHub, repo: str, workflow: str, sha: str) -> Json | None:
    """Return a green merge-queue run of workflow that tested sha or its exact tree, or None."""
    runs = f"repos/{repo}/actions/workflows/{workflow}/runs"
    for run in records(gh.get(f"{runs}?head_sha={sha}&per_page=50"), "workflow_runs"):
        if (
            _trusted_queue_run(run, repo)
            and run.get("head_sha") == sha
            and _gate_passed(gh, repo, run)
        ):
            return run
    tree = field_of(field_of(gh.get(f"repos/{repo}/git/commits/{sha}"), "tree", dict), "sha", str)
    for run in records(gh.get(f"{runs}?event=push&per_page=50"), "workflow_runs"):
        head = run.get("head_commit")
        if (
            _trusted_queue_run(run, repo)
            and isinstance(head, dict)
            and head.get("tree_id") == tree
            and _gate_passed(gh, repo, run)
        ):
            return run
    return None


def cmd_queue_verified(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="verdict.py queue-verified")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--workflow", required=True, help="the workflow file name, e.g. ci.yml")
    parser.add_argument("--sha", required=True, help="the pushed commit")
    opts = parser.parse_args(args)

    try:
        run = _queue_pass(GitHub.from_env(), opts.repo, opts.workflow, opts.sha)
    except GitHubError as err:
        print(f"::warning::queue-verified: merge-queue runs are unreadable ({err}) — full tier")
        run = None
    run_id = str(field_of(run, "id", int)) if run else ""
    run_url = text_of(run, "html_url") if run else ""
    outputs = os.environ.get("GITHUB_OUTPUT")
    if outputs:
        with Path(outputs).open("a") as handle:
            handle.write(f"queue_run={run_id}\nqueue_run_url={run_url}\n")
    if run:
        print(f"queue-verified: {opts.sha[:12]} passed the merge queue in run {run_id} ({run_url})")
    else:
        print(f"queue-verified: no green merge-queue run on {opts.sha[:12]} — full tier")
    return 0


def cmd_flaky_tests(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="verdict.py flaky-tests")
    parser.add_argument("output", help="the pytest output the flake gate captured")
    parser.add_argument("--out", required=True, help="where to write the JSON list")
    opts = parser.parse_args(args)
    found = output_findings.flaky_tests(Path(opts.output).read_text(errors="replace"))
    Path(opts.out).write_text(json.dumps(found))
    print(f"flaky-tests: {len(found)} test(s) passed only on rerun")
    return 0


def _flaky_issue_titles(gh: GitHub, repo: str) -> dict[str, Json]:
    """Index every issue carrying the flaky label, open or closed, by title; the newest wins."""
    issues: dict[str, Json] = {}
    page = 1
    while True:
        batch = gh.get_list(
            f"repos/{repo}/issues?labels={FLAKY_LABEL}&state=all&per_page={FLAKY_ISSUES_PER_PAGE}&page={page}"
        )
        for issue in batch:
            issues.setdefault(text_of(issue, "title"), issue)
        if len(batch) < FLAKY_ISSUES_PER_PAGE:
            return issues
        page += 1


def _flaky_issue_body(test: FlakyTest, run_url: str, occurrences: int) -> str:
    traceback = test["traceback"][-FLAKY_TRACEBACK_CHARS:]
    return (
        "Passed only on pytest's rerun in the merge queue or on master.\n\n"
        f"- Last seen: {run_url}\n"
        f"- Occurrences: {occurrences}\n\n"
        f"First attempt:\n\n````\n{traceback}\n````\n"
    )


def _record_flake(
    gh: GitHub, repo: str, issues: dict[str, Json], test: FlakyTest, run_url: str
) -> None:
    title = f"{FLAKY_TITLE_PREFIX}{test['nodeid']}"[:FLAKY_TITLE_CHARS]
    issue = issues.get(title)
    if issue is None:
        body = _flaky_issue_body(test, run_url, 1)
        gh.post(f"repos/{repo}/issues", {"title": title, "body": body, "labels": [FLAKY_LABEL]})
        return
    previous = str(issue.get("body") or "")
    seen = FLAKY_OCCURRENCES.search(previous)
    occurrences = int(seen["count"]) if seen else 0
    if f"Last seen: {run_url}\n" not in previous:
        occurrences += 1
    body = _flaky_issue_body(test, run_url, max(occurrences, 1))
    number = field_of(issue, "number", int)
    gh.send("PATCH", f"repos/{repo}/issues/{number}", {"body": body, "state": "open"})


def cmd_flaky_issues(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="verdict.py flaky-issues")
    parser.add_argument("report", help="the JSON `flaky-tests` wrote")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-url", required=True)
    opts = parser.parse_args(args)

    report_path = Path(opts.report)
    if not report_path.exists():
        print(f"flaky-issues: no report at {report_path} — the slice never reached its flake gate")
        return 0
    flaky = cast("list[FlakyTest]", json.loads(report_path.read_text()))
    if not flaky:
        print("flaky-issues: no flaky tests this run")
        return 0
    try:
        gh = GitHub.from_env()
        issues = _flaky_issue_titles(gh, opts.repo)
    except GitHubError as err:
        print(f"::warning::flaky-issues: {len(flaky)} flaky test(s) not tracked ({err})")
        return 0
    for test in flaky:
        try:
            _record_flake(gh, opts.repo, issues, test, opts.run_url)
        except GitHubError as err:
            print(f"::warning::flaky-issues: {test['nodeid']} not tracked ({err})")
            continue
        print(f"flaky-issues: tracked {test['nodeid']}")
    return 0


SUBCOMMANDS = {
    "emit": cmd_emit,
    "consolidate": cmd_consolidate,
    "check-ownership": cmd_check_ownership,
    "dir": cmd_dir,
    "pytest-verdict": cmd_pytest_verdict,
    "regression-proof-scope": cmd_regression_proof_scope,
    "regression-proof-select": cmd_regression_proof_select,
    "regression-proof-base-support": cmd_regression_proof_base_support,
    "regression-proof-importable": cmd_regression_proof_importable,
    "regression-proof-verdict": cmd_regression_proof_verdict,
    "check": cmd_check,
    "sarif": cmd_sarif,
    "post-statuses": cmd_post_statuses,
    "reuse-plan": cmd_reuse_plan,
    "passed-jobs": cmd_passed_jobs,
    "queue-verified": cmd_queue_verified,
    "flaky-tests": cmd_flaky_tests,
    "flaky-issues": cmd_flaky_issues,
}


def main() -> int:
    argv = sys.argv[1:]
    sub = argv[0] if argv else ""
    handler = SUBCOMMANDS.get(sub)
    if handler is None:
        print(f"verdict.py: unknown subcommand '{sub}'", file=sys.stderr)
        print(f"usage: verdict.py <{' | '.join(SUBCOMMANDS)}> [args]", file=sys.stderr)
        return 2
    return handler(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
