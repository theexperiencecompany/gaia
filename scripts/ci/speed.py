#!/usr/bin/env python3
"""speed.py — did the merge queue or a deploy get slower?

    check --run-id ID
        Compare the green CI run ID and the green runs before it (merge queue
        batches, or master pushes, whichever ID is) step by step. A step that got
        slower gets a `ci-slower` issue naming what landed when it started, and
        one Slack message. The issue is closed, with a message, once the step is
        back to its usual time. Rules in lib/ci_speed.py.

Agents read the open issues through `mise ci:status`.

Env: SLACK_WEBHOOK, GITHUB_REPOSITORY, GH_TOKEN (actions: read, contents: read, issues: write).
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
import os
import sys
from typing import cast

from lib import ci_speed, slack
from lib.ci_speed import Run, Slowdown
from lib.github import GitHub, GitHubError, Json, field_of, records, text_of

WORKFLOW = "ci.yml"
SCREENS_WORKFLOW = "web-screens.yml"
QUEUE_BRANCH_PREFIX = "gitea-mq/"
PRODUCTION_BRANCH = "master"
# The job that puts a backend release live; a master run without it deployed nothing.
DEPLOY_JOB_SUFFIX = "trigger-deploy / deploy"
# The label `mise pr:ship` adds.
SHIPPED_LABEL = "merge-queue"
MAX_LANDED = 6
FETCH_WORKERS = 6
DIGEST_MAX_RUNS_PER_KIND = 40


SETUP_STEP_MARKERS = (
    "actions/checkout",
    "setup-node-pnpm",
    "setup-uv",
    "setup-python-test-env",
    "Install Python",
    "Install the Node packages",
    "Install the packages",
    "Install the web app",
    "Install web deploy tools",
    "Install CLI Node packages",
    "Install nx",
    "Install uv",
    "Install Go",
    "Set up Java",
    "Set up Go",
    "Restore ",
    "Checkout ",
)


def _kind(branch: str, event: str = "push", workflow_path: str = "") -> str | None:
    if workflow_path.endswith(f"/{SCREENS_WORKFLOW}") or workflow_path == SCREENS_WORKFLOW:
        return ci_speed.SCREENS
    if event == "pull_request":
        return ci_speed.PR
    if branch.startswith(QUEUE_BRANCH_PREFIX):
        return ci_speed.QUEUE
    return ci_speed.DEPLOY if branch == PRODUCTION_BRANCH else None


def _seconds(started: str, ended: str) -> float:
    return (datetime.fromisoformat(ended) - datetime.fromisoformat(started)).total_seconds()


def _is_setup_step(name: str) -> bool:
    return any(marker in name for marker in SETUP_STEP_MARKERS)


def _timings(kind: str, run: Json, jobs: Sequence[Json]) -> dict[str, float]:
    """Return the seconds each green job and step took, plus whole-run and fleet metrics."""
    seconds: dict[str, float] = {}
    ends: list[str] = []
    deployed = False
    total_runner = 0.0
    total_setup = 0.0
    max_queue_wait = 0.0
    saw_queue_wait = False
    for job in jobs:
        if text_of(job, "conclusion") != "success":
            continue
        raw_name = text_of(job, "name")
        name = ci_speed.normalize_job_name(raw_name)
        deployed = deployed or raw_name.endswith(DEPLOY_JOB_SUFFIX)
        started = text_of(job, "started_at")
        completed = text_of(job, "completed_at")
        ends.append(completed)
        dur = _seconds(started, completed)
        total_runner += dur
        created = job.get("created_at")
        if isinstance(created, str) and created:
            saw_queue_wait = True
            max_queue_wait = max(max_queue_wait, _seconds(created, started))
        job_key = ci_speed.step_key(kind, name, "")
        seconds[job_key] = max(seconds.get(job_key, 0.0), dur)
        for step in records(job, "steps"):
            if text_of(step, "conclusion") == "success" and text_of(step, "completed_at"):
                step_name = text_of(step, "name")
                sdur = _seconds(text_of(step, "started_at"), text_of(step, "completed_at"))
                if _is_setup_step(step_name):
                    total_setup += sdur
                skey = ci_speed.step_key(kind, name, step_name)
                seconds[skey] = max(seconds.get(skey, 0.0), sdur)
    if ends and (kind in (ci_speed.QUEUE, ci_speed.PR, ci_speed.SCREENS) or deployed):
        seconds[ci_speed.step_key(kind, ci_speed.WHOLE_RUN, "")] = _seconds(
            text_of(run, "run_started_at"), max(ends)
        )
        seconds[ci_speed.step_key(kind, ci_speed.RUNNER_TIME, "")] = total_runner
        if total_setup > 0:
            seconds[ci_speed.step_key(kind, ci_speed.SETUP_TIME, "")] = total_setup
        if saw_queue_wait:
            seconds[ci_speed.step_key(kind, ci_speed.MAX_QUEUE_WAIT, "")] = max_queue_wait
    return seconds


def _shipped_to_merged(gh: GitHub, repo: str, sha: str) -> dict[str, float]:
    """Time the PR a master commit merged from its first `mise pr:ship`; empty when it was not shipped."""
    for pull in gh.get_list(f"repos/{repo}/commits/{sha}/pulls"):
        if pull.get("merge_commit_sha") != sha:
            continue
        events = gh.get_list(
            f"repos/{repo}/issues/{field_of(pull, 'number', int)}/events?per_page=100"
        )
        shipped = [
            text_of(event, "created_at")
            for event in events
            if event.get("event") == "labeled"
            and text_of(field_of(event, "label", dict), "name") == SHIPPED_LABEL
        ]
        if shipped:
            merged = text_of(pull, "merged_at")
            return {ci_speed.SHIPPED_TO_MERGED: _seconds(min(shipped), merged)}
    return {}


def _runs_until(gh: GitHub, repo: str, last: Json, kind: str) -> list[Run]:
    """Return the green runs of a kind up to and including last, oldest first."""
    picked: list[Json] = []
    workflow = SCREENS_WORKFLOW if kind == ci_speed.SCREENS else WORKFLOW
    event = "pull_request" if kind == ci_speed.PR else "push"
    event_query = "" if kind == ci_speed.SCREENS else f"event={event}&"
    listing = (
        f"repos/{repo}/actions/workflows/{workflow}/runs?{event_query}status=success&per_page=100"
    )
    for run in gh.each(listing, "workflow_runs"):
        if text_of(run, "created_at") > text_of(last, "created_at"):
            continue
        if _kind(text_of(run, "head_branch"), event, str(run.get("path") or workflow)) == kind:
            picked.append(run)
        if len(picked) == ci_speed.RUNS_NEEDED:
            break

    def timed(run: Json) -> Run:
        run_id = field_of(run, "id", int)
        jobs = gh.collect(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", "jobs")
        sha = text_of(run, "head_sha")
        seconds = _timings(kind, run, jobs)
        if kind == ci_speed.DEPLOY:
            seconds |= _shipped_to_merged(gh, repo, sha)
        return Run(text_of(run, "html_url"), sha, seconds)

    with ThreadPoolExecutor(FETCH_WORKERS) as pool:
        return list(pool.map(timed, reversed(picked)))


def _landed(gh: GitHub, repo: str, slow: Slowdown) -> list[str]:
    """Return the commit subjects between the last normal run and the first slow one."""
    if slow.last_normal is None:
        return ["unknown: it was slow in every run compared"]
    span = f"{slow.last_normal.sha}...{slow.first_slow.sha}"
    try:
        commits = records(gh.get(f"repos/{repo}/compare/{span}"), "commits")
    except GitHubError as err:
        # The queue deletes a batch's branch, and GitHub may drop its commit with it.
        print(f"::warning::speed: could not list what landed in {span} ({err})")
        return ["unknown: GitHub no longer has one of the two commits"]
    subjects = [
        text_of(field_of(commit, "commit", dict), "message").splitlines()[0] for commit in commits
    ]
    subjects.reverse()
    if len(subjects) > MAX_LANDED:
        return [*subjects[:MAX_LANDED], f"and {len(subjects) - MAX_LANDED} more"]
    return subjects or ["nothing: the same commit ran slower"]


def _issues(gh: GitHub, repo: str) -> dict[str, Json]:
    """Index the newest issue of every step, open or closed, by the step's key."""
    issues: dict[str, Json] = {}
    listing = f"repos/{repo}/issues?labels={ci_speed.ISSUE_LABEL}&state=all&per_page=100"
    for issue in gh.get_list(listing):
        issues.setdefault(text_of(issue, "title").removeprefix(ci_speed.TITLE_PREFIX), issue)
    return issues


def _accepted(issues: dict[str, Json]) -> dict[str, float]:
    """Return the seconds a person accepted by closing the step's issue as not planned."""
    accepted: dict[str, float] = {}
    for key, issue in issues.items():
        numbers = ci_speed.recorded(text_of(issue, "body"))
        if numbers and text_of(issue, "state_reason") == "not_planned":
            accepted[key] = numbers["now"]
    return accepted


def _open_issue(gh: GitHub, repo: str, slow: Slowdown, landed: Sequence[str]) -> str:
    raw, _ = gh.send(
        "POST",
        f"repos/{repo}/issues",
        {
            "title": ci_speed.issue_title(slow.key),
            "body": ci_speed.issue_body(slow, landed),
            "labels": [ci_speed.ISSUE_LABEL],
        },
    )
    created = cast("Json", json.loads(raw))
    return text_of(created, "html_url")


def _close_recovered(
    gh: GitHub, repo: str, kind: str, runs: Sequence[Run], issues: dict[str, Json]
) -> list[str]:
    closed: list[str] = []
    prefix = f"{kind}: "
    for key, issue in issues.items():
        numbers = ci_speed.recorded(text_of(issue, "body"))
        if text_of(issue, "state") != "open" or not key.startswith(prefix) or numbers is None:
            continue
        # Map legacy per-shard alert keys (e.g. `web-e2e-screen (1/3)`) to the collapsed
        # `(max shard)` series so renaming shards never falsely closes an active slowdown.
        rest = key.removeprefix(prefix)
        job_part, _, step_part = rest.partition(" / ")
        lookup_key = ci_speed.step_key(kind, ci_speed.normalize_job_name(job_part), step_part)
        if ci_speed.recovered(lookup_key, numbers["usual"], runs):
            gh.send(
                "PATCH",
                f"repos/{repo}/issues/{field_of(issue, 'number', int)}",
                {"state": "closed", "state_reason": "completed"},
            )
            closed.append(key)
    return closed


def cmd_check(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="speed.py check")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run-id", type=int)
    group.add_argument(
        "--latest-pr",
        action="store_true",
        help="compare the latest green pull_request runs against the PR fast-tier budgets",
    )
    opts = parser.parse_args(args)
    webhook = slack.webhook_from_env("speed")
    if webhook is None:
        return 1
    repo = os.environ["GITHUB_REPOSITORY"]
    gh = GitHub.from_env()
    if opts.latest_pr:
        latest = next(
            gh.each(
                f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?event=pull_request&status=success&per_page=10",
                "workflow_runs",
            ),
            None,
        )
        if latest is None:
            print("speed: no green pull_request runs yet")
            return 0
        last = latest
        kind = ci_speed.PR
    else:
        run_id = cast("int", opts.run_id)
        last = gh.get(f"repos/{repo}/actions/runs/{run_id}")
        kind = _kind(
            text_of(last, "head_branch"),
            str(last.get("event") or "push"),
            str(last.get("path") or ""),
        )
        if kind is None or text_of(last, "conclusion") != "success":
            print(f"speed: run {run_id} is not a green merge queue, PR, deploy, or web-screens run")
            return 0
    runs = _runs_until(gh, repo, last, kind)
    issues = _issues(gh, repo)
    tracked = {key for key, issue in issues.items() if text_of(issue, "state") == "open"}
    found = [
        slow for slow in ci_speed.slowdowns(runs, _accepted(issues)) if slow.key not in tracked
    ]
    reported: list[tuple[Slowdown, str, Sequence[str]]] = []
    for slow in found:
        landed = _landed(gh, repo, slow)
        reported.append((slow, _open_issue(gh, repo, slow, landed), landed))
    if reported:
        slack.post(webhook, ci_speed.slower_message(reported))
    if closed := _close_recovered(gh, repo, kind, runs, issues):
        slack.post(webhook, ci_speed.recovered_message(closed))
    print(
        f"speed: {kind}, {len(runs)} runs compared: {len(reported)} step(s) got slower,"
        f" {len(closed)} back to normal, {len(tracked) - len(closed)} still slow"
    )
    return 0


def _runs_since(gh: GitHub, repo: str, since_iso: str, kind: str) -> list[Run]:
    """Return up to DIGEST_MAX_RUNS_PER_KIND green runs of `kind` created since `since_iso`."""
    workflow = SCREENS_WORKFLOW if kind == ci_speed.SCREENS else WORKFLOW
    event = "pull_request" if kind == ci_speed.PR else "push"
    event_query = "" if kind == ci_speed.SCREENS else f"event={event}&"
    listing = (
        f"repos/{repo}/actions/workflows/{workflow}/runs?{event_query}status=success&per_page=100"
    )
    picked: list[Json] = []
    for run in gh.each(listing, "workflow_runs"):
        if text_of(run, "created_at") < since_iso:
            break
        if _kind(text_of(run, "head_branch"), event, str(run.get("path") or workflow)) == kind:
            picked.append(run)
        if len(picked) >= DIGEST_MAX_RUNS_PER_KIND:
            break

    def timed(run: Json) -> Run:
        run_id = field_of(run, "id", int)
        jobs = gh.collect(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", "jobs")
        return Run(text_of(run, "html_url"), text_of(run, "head_sha"), _timings(kind, run, jobs))

    with ThreadPoolExecutor(FETCH_WORKERS) as pool:
        return list(pool.map(timed, reversed(picked)))


def cmd_digest(args: list[str]) -> int:
    """Post the weekly CI speed scorecard and ceiling auto-tighten suggestions to Slack."""
    parser = argparse.ArgumentParser(prog="speed.py digest")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument(
        "--dry-run", action="store_true", help="print the scorecard without posting"
    )
    opts = parser.parse_args(args)
    webhook = None if opts.dry_run else slack.webhook_from_env("speed")
    if not opts.dry_run and webhook is None:
        return 1
    repo = os.environ["GITHUB_REPOSITORY"]
    gh = GitHub.from_env()
    since_iso = (datetime.now(UTC) - timedelta(days=opts.days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs_by_kind = {
        kind: _runs_since(gh, repo, since_iso, kind)
        for kind in (ci_speed.QUEUE, ci_speed.PR, ci_speed.DEPLOY, ci_speed.SCREENS)
    }
    suggestions = ci_speed.tighten_suggestions(runs_by_kind)
    message = ci_speed.weekly_scorecard_message(runs_by_kind, suggestions, days=opts.days)
    if opts.dry_run:
        print(message)
    elif webhook is not None:
        slack.post(webhook, message)
    return 0


COMMANDS = {"check": cmd_check, "digest": cmd_digest}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in COMMANDS:
        print(__doc__, file=sys.stderr)
        return 2
    return COMMANDS[argv[1]](argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
