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
from datetime import datetime
import json
import os
import sys
from typing import cast

from lib import ci_speed, slack
from lib.ci_speed import Run, Slowdown
from lib.github import GitHub, GitHubError, Json, field_of, records, text_of

WORKFLOW = "ci.yml"
QUEUE_BRANCH_PREFIX = "gitea-mq/"
PRODUCTION_BRANCH = "master"
# The job that puts a backend release live; a master run without it deployed nothing.
DEPLOY_JOB_SUFFIX = "trigger-deploy / deploy"
# The label `mise pr:ship` adds.
SHIPPED_LABEL = "merge-queue"
MAX_LANDED = 6
FETCH_WORKERS = 6


def _kind(branch: str) -> str | None:
    if branch.startswith(QUEUE_BRANCH_PREFIX):
        return ci_speed.QUEUE
    return ci_speed.DEPLOY if branch == PRODUCTION_BRANCH else None


def _seconds(started: str, ended: str) -> float:
    return (datetime.fromisoformat(ended) - datetime.fromisoformat(started)).total_seconds()


def _timings(kind: str, run: Json, jobs: Sequence[Json]) -> dict[str, float]:
    """Return the seconds each green job and step took, and the whole run when it did its whole work."""
    seconds: dict[str, float] = {}
    ends: list[str] = []
    deployed = False
    for job in jobs:
        if text_of(job, "conclusion") != "success":
            continue
        name = text_of(job, "name")
        deployed = deployed or name.endswith(DEPLOY_JOB_SUFFIX)
        ends.append(text_of(job, "completed_at"))
        seconds[ci_speed.step_key(kind, name, "")] = _seconds(
            text_of(job, "started_at"), text_of(job, "completed_at")
        )
        for step in records(job, "steps"):
            if text_of(step, "conclusion") == "success" and text_of(step, "completed_at"):
                seconds[ci_speed.step_key(kind, name, text_of(step, "name"))] = _seconds(
                    text_of(step, "started_at"), text_of(step, "completed_at")
                )
    if ends and (kind == ci_speed.QUEUE or deployed):
        seconds[ci_speed.step_key(kind, ci_speed.WHOLE_RUN, "")] = _seconds(
            text_of(run, "run_started_at"), max(ends)
        )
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
    listing = (
        f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?event=push&status=success&per_page=100"
    )
    for run in gh.each(listing, "workflow_runs"):
        if text_of(run, "created_at") > text_of(last, "created_at"):
            continue
        if _kind(text_of(run, "head_branch")) == kind:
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
    for key, issue in issues.items():
        numbers = ci_speed.recorded(text_of(issue, "body"))
        if text_of(issue, "state") != "open" or not key.startswith(f"{kind}: ") or numbers is None:
            continue
        if ci_speed.recovered(key, numbers["usual"], runs):
            gh.send(
                "PATCH",
                f"repos/{repo}/issues/{field_of(issue, 'number', int)}",
                {"state": "closed", "state_reason": "completed"},
            )
            closed.append(key)
    return closed


def cmd_check(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="speed.py check")
    parser.add_argument("--run-id", type=int, required=True)
    run_id = cast("int", parser.parse_args(args).run_id)
    webhook = slack.webhook_from_env("speed")
    if webhook is None:
        return 1
    repo = os.environ["GITHUB_REPOSITORY"]
    gh = GitHub.from_env()
    last = gh.get(f"repos/{repo}/actions/runs/{run_id}")
    kind = _kind(text_of(last, "head_branch"))
    if kind is None or text_of(last, "conclusion") != "success":
        print(f"speed: run {run_id} is not a green merge queue or master run")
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


COMMANDS = {"check": cmd_check}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in COMMANDS:
        print(__doc__, file=sys.stderr)
        return 2
    return COMMANDS[argv[1]](argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
