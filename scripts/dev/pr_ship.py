#!/usr/bin/env python3
"""mise pr:ship <PR> [<PR> ...] — take PRs from a green gate through the merge queue to a deployed master.

For each PR, in order: refuse it when it is closed, a draft or has an unresolved
review thread; wait for its quality-gate to pass (a red gate prints what
`mise ci:status` would and stops); then enqueue it — `gh stack merge <PR> --yes`
for a PR in a gh stack, the GraphQL enqueuePullRequest mutation otherwise.
Then follow every PR through the queue. An ejected PR prints the queue's
reason and its merge group's failing lanes. Once all have merged, the deploy of
the newest merge commit is watched as `mise ci:watch master` watches it.

A GitHub outage that outlasts lib/github.py's retries skips one poll, not the run.

Exit codes: 0 = every PR merged and the deploy succeeded;
            1 = a PR is not shippable, a gate went red, a PR left the queue, the deploy
                failed, or a wait ran out;
            2 = usage, auth or config error.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
import ci_remote
from gaia_gh import eprint, exit_code, parse_repo
from lib.github import GitHub, GitHubError, Json, field_of, records

T = TypeVar("T")

DEFAULT_INTERVAL_S = 30
# One budget per wait (gate, queue, deploy), as `mise ci:watch` uses.
DEFAULT_MAX_WAIT_S = 3600
DEFAULT_TIMEOUT_S = 45
# A push's CI run shows up within seconds; one still missing after this never started.
NO_RUN_GRACE_S = 120
MAX_THREADS = 100
MERGE_GROUP_BRANCH = "gh-readonly-queue/{base}/pr-{number}-"
MERGED_REMOVAL = "merged"

PR_QUERY = f"""
query($owner:String!,$name:String!,$number:Int!){{
  repository(owner:$owner,name:$name){{ pullRequest(number:$number){{
    id number state isDraft headRefName baseRefName isInMergeQueue mergedAt
    mergeCommit{{ oid }} stack{{ number }}
    reviewThreads(first:{MAX_THREADS}){{ totalCount nodes{{ isResolved }} }}
    timelineItems(itemTypes:[REMOVED_FROM_MERGE_QUEUE_EVENT], last:1){{
      nodes{{ ... on RemovedFromMergeQueueEvent{{ id reason }} }} }}
  }} }} }}
"""
ENQUEUE_MUTATION = """
mutation($id:ID!){ enqueuePullRequest(input:{pullRequestId:$id}){ mergeQueueEntry{ position state } } }
"""


class ShipError(Exception):
    """A PR that cannot ship; main prints why and exits with code."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Removal:
    """The newest RemovedFromMergeQueueEvent on a PR."""

    event_id: str
    reason: str


@dataclass(frozen=True)
class PrState:
    node_id: str
    number: int
    state: str
    is_draft: bool
    head: str
    base: str
    in_queue: bool
    merged_at: str | None
    merge_commit: str | None
    stacked: bool
    unresolved_threads: int
    last_removal: Removal | None


@dataclass(frozen=True)
class Budget:
    interval: int
    max_wait: int


def read_pr(repo: ci_remote.Repo, number: int) -> PrState:
    variables = {"owner": repo.owner, "name": repo.name, "number": number}
    data = repo.github.graphql(PR_QUERY, variables)
    pr = field_of(field_of(data, "repository", dict), "pullRequest", dict)
    threads = field_of(pr, "reviewThreads", dict)
    nodes = records(threads, "nodes")
    if field_of(threads, "totalCount", int) > len(nodes):
        raise ShipError(f"#{number} has more than {MAX_THREADS} review threads; read them by hand")
    removals = records(field_of(pr, "timelineItems", dict), "nodes")
    merge_commit = pr.get("mergeCommit")
    return PrState(
        node_id=field_of(pr, "id", str),
        number=number,
        state=field_of(pr, "state", str),
        is_draft=field_of(pr, "isDraft", bool),
        head=field_of(pr, "headRefName", str),
        base=field_of(pr, "baseRefName", str),
        in_queue=field_of(pr, "isInMergeQueue", bool),
        merged_at=pr.get("mergedAt") if isinstance(pr.get("mergedAt"), str) else None,
        merge_commit=field_of(merge_commit, "oid", str) if isinstance(merge_commit, dict) else None,
        stacked=isinstance(pr.get("stack"), dict),
        unresolved_threads=sum(1 for t in nodes if not t.get("isResolved")),
        last_removal=Removal(
            field_of(removals[-1], "id", str), field_of(removals[-1], "reason", str)
        )
        if removals
        else None,
    )


def refuse_unshippable(pr: PrState) -> None:
    if pr.state == "CLOSED":
        raise ShipError(f"#{pr.number} is closed")
    if pr.is_draft:
        raise ShipError(f"#{pr.number} is a draft; mark it ready for review first")
    if pr.unresolved_threads:
        raise ShipError(
            f"#{pr.number} has {ci_remote.plural(pr.unresolved_threads, 'unresolved review thread')}, "
            f"and the queue refuses it until they are resolved: `mise pr:comments {pr.number}`"
        )


def poll(read: Callable[[], T | None], what: str, budget: Budget) -> T:
    """Call read every interval until it returns a value; a transient outage skips one poll."""
    deadline = time.monotonic() + budget.max_wait
    while True:
        try:
            result = read()
        except GitHubError as err:
            if not err.transient or time.monotonic() + budget.interval > deadline:
                raise
            eprint(f"pr:ship {datetime.now(UTC).strftime('%H:%M:%S')}: poll skipped — {err}")
            result = None
        if result is not None:
            return result
        if time.monotonic() + budget.interval > deadline:
            raise ShipError(f"{what}: still waiting after {budget.max_wait}s")
        time.sleep(budget.interval)


class RunWatch:
    """Fails a wait on a head no gate run exists for, once the grace a fresh push needs has passed."""

    def __init__(self) -> None:
        self.missing_since: float | None = None

    def check(self, pr: PrState, report: Json) -> None:
        if report["gate_runs"]:
            self.missing_since = None
            return
        now = time.monotonic()
        if self.missing_since is None:
            self.missing_since = now
        if now - self.missing_since >= NO_RUN_GRACE_S:
            raise ShipError(
                f"no CI run exists for {report['head']['sha']}: close and reopen the PR or push "
                f"(#{pr.number})"
            )


def gate_passed(repo: ci_remote.Repo, pr: PrState, watch: RunWatch) -> bool | None:
    """Return True once the PR's quality-gate passed, None while it is still coming."""
    target = ci_remote.Target(pr.head, pr.number)
    report, _ = ci_remote.snapshot_once(repo, target, with_stack=False)
    meta = report["pr"] or {}
    if report["blocking_red"] or meta.get("mergeable") == "CONFLICTING":
        print(json.dumps(ci_remote.compact_report(report), indent=2))
        raise ShipError(f"#{pr.number} cannot pass its gate: see the report above")
    watch.check(pr, report)
    gate = [c for c in report["checks"] if c["name"] == ci_remote.GATE_CHECK]
    return True if gate and all(c["status"] == "passed" for c in gate) else None


def enqueue(repo: ci_remote.Repo, pr: PrState, timeout_s: int) -> None:
    if not pr.stacked:
        repo.github.graphql(ENQUEUE_MUTATION, {"id": pr.node_id})
        print(f"#{pr.number}: enqueued")
        return
    proc = subprocess.run(
        ["gh", "stack", "merge", str(pr.number), "--yes"],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    if proc.returncode != 0:
        raise ShipError(f"`gh stack merge {pr.number} --yes` failed: {proc.stderr.strip()}")
    print(f"#{pr.number}: its stack is enqueued up to it (gh stack merge)")


def merge_group_run(repo: ci_remote.Repo, pr: PrState) -> Json | None:
    """Return the newest merge-group run the queue built for the PR, None when it built none."""
    runs, _ = ci_remote.fetch_pages(repo, "actions/runs", "workflow_runs", "event=merge_group&")
    prefix = MERGE_GROUP_BRANCH.format(base=pr.base, number=pr.number)
    ours = [run for run in runs if str(run.get("head_branch", "")).startswith(prefix)]
    return max(ours, key=lambda run: field_of(run, "id", int)) if ours else None


def explain_ejection(repo: ci_remote.Repo, pr: PrState, reason: str) -> None:
    print(f"#{pr.number} left the merge queue: {reason}")
    run = merge_group_run(repo, pr)
    if run is None:
        print("  The queue built no merge group for it, so no lane ran.")
        return
    branch, sha = field_of(run, "head_branch", str), field_of(run, "head_sha", str)
    report, _ = ci_remote.snapshot_once(
        repo, ci_remote.Target(branch, None, sha=sha), with_stack=False
    )
    ci_remote.render(report, verbose=False)


def queue_outcome(repo: ci_remote.Repo, pr: PrState, before: Removal | None) -> PrState | None:
    """Return the PR once it merged or left the queue, None while it is still queued."""
    now = read_pr(repo, pr.number)
    if now.state == "MERGED":
        print(f"#{pr.number}: merged as {now.merge_commit}")
        return now
    if now.state == "CLOSED":
        raise ShipError(f"#{pr.number} was closed while queued")
    removal = now.last_removal
    # The queue also records a removal when it merges a PR, a read or two before the state says so.
    if removal is None or removal == before or removal.reason == MERGED_REMOVAL or now.in_queue:
        return None
    return now


def follow_queue(
    repo: ci_remote.Repo, queued: dict[int, Removal | None], prs: dict[int, PrState], budget: Budget
) -> list[PrState]:
    """Wait until every queued PR merged or left the queue; return the merged ones, or raise."""
    outcomes: dict[int, PrState] = {}

    def settled() -> bool | None:
        for number, before in queued.items():
            if number not in outcomes and (done := queue_outcome(repo, prs[number], before)):
                outcomes[number] = done
        return True if len(outcomes) == len(queued) else None

    poll(settled, "merge queue", budget)
    ejected = [pr for pr in outcomes.values() if pr.state != "MERGED"]
    for pr in ejected:
        explain_ejection(repo, pr, pr.last_removal.reason if pr.last_removal else "unknown")
    if ejected:
        numbers = ", ".join(f"#{pr.number}" for pr in ejected)
        raise ShipError(
            f"{numbers} left the merge queue; fix the lanes above and run pr:ship again"
        )
    return list(outcomes.values())


def watch_deploy(repo: ci_remote.Repo, merge_commit: str, budget: Budget) -> int:
    """Watch master's run for the commit as `mise ci:watch master` does, rollback included."""
    options = ci_remote.Options(
        as_json=False,
        compact=False,
        verbose=False,
        watch=True,
        fail_fast=True,
        with_stack=False,
        stack_only=False,
        rerun_timeouts=False,
        interval=budget.interval,
        max_wait=budget.max_wait,
        timeout_s=repo.timeout_s,
    )
    target = ci_remote.Target(ci_remote.TRUNK, None, sha=merge_commit)
    report, code = ci_remote.watch(repo, target, options)
    ci_remote.render(report, verbose=False)
    return code


def ship(repo: ci_remote.Repo, numbers: list[int], budget: Budget) -> int:
    prs = {number: read_pr(repo, number) for number in numbers}
    # Every PR is checked before any wait, so a thread on the last PR fails in seconds.
    for pr in prs.values():
        refuse_unshippable(pr)
    queued: dict[int, Removal | None] = {}
    merged: list[PrState] = []
    for number in numbers:
        pr = read_pr(repo, number)
        if pr.state == "MERGED":
            print(f"#{number}: already merged")
            merged.append(pr)
            continue
        if not pr.in_queue:
            print(f"#{number}: waiting for {ci_remote.GATE_CHECK}")
            watch = RunWatch()
            poll(
                lambda pr=pr, watch=watch: gate_passed(repo, pr, watch),
                f"#{number}'s {ci_remote.GATE_CHECK}",
                budget,
            )
            # Threads can be opened while the gate runs, and the queue refuses those.
            pr = read_pr(repo, number)
            refuse_unshippable(pr)
            if not pr.in_queue:
                enqueue(repo, pr, repo.timeout_s)
        queued[number] = pr.last_removal
        prs[number] = pr
    merged += follow_queue(repo, queued, prs, budget)
    newest = max(merged, key=lambda pr: pr.merged_at or "")
    if newest.merge_commit is None:
        raise ShipError(f"#{newest.number} merged but GitHub reports no merge commit")
    print(f"Watching the deploy of {newest.merge_commit} (#{newest.number}).")
    return watch_deploy(repo, newest.merge_commit, budget)


def positive_int(raw: str) -> int:
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be >= 1")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gate, enqueue and follow PRs through the merge queue, then watch the deploy."
    )
    parser.add_argument("prs", nargs="+", type=positive_int, metavar="PR", help="PR numbers")
    parser.add_argument(
        "--interval", type=positive_int, default=DEFAULT_INTERVAL_S, help="seconds between polls"
    )
    parser.add_argument(
        "--max-wait",
        type=positive_int,
        default=DEFAULT_MAX_WAIT_S,
        help="seconds each wait (gate, queue, deploy) may take",
    )
    parser.add_argument(
        "--timeout",
        type=positive_int,
        default=DEFAULT_TIMEOUT_S,
        help="per-network-call timeout seconds",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    owner, name = parse_repo()
    try:
        github = replace(GitHub.from_env(), timeout=float(args.timeout))
        repo = ci_remote.Repo(owner, name, args.timeout, github)
        return ship(repo, args.prs, Budget(args.interval, args.max_wait))
    except (GitHubError, ci_remote.CiRemoteError, ShipError) as err:
        code = exit_code(err) if isinstance(err, GitHubError) else err.code
        eprint(f"pr:ship: {err}")
        return code


if __name__ == "__main__":
    sys.exit(main())
