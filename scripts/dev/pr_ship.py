#!/usr/bin/env python3
"""mise pr:ship <PR> [<PR> ...] — hand PRs to gitea-mq, the merge queue that lands them on master.

gitea-mq enqueues a PR when it carries the `merge-queue` label, tests up to five queued PRs
together on a batch branch (lint, tests, mutation and everything else the PR's own pushes
skip) and lands each one as its own squash merge on master. An ejected PR gets a comment
from gitea-mq. Each PR is refused when it is not open, a draft, has unresolved review
threads, or has a title the master ruleset rejects; more than MAX_FILES changed files is a
warning, and so is a changed module CI mutates with no passed mutation run on the PR's head
commit, since only the queue would find out. Then:

  - a PR on master is labelled as it is: nothing is merged, squashed or pushed, so the checks
    its last push already passed still hold and it enters a batch at once. It is refused when
    GitHub reports it CONFLICTING with master: merge origin/master into the branch, push, rerun;
  - a stack is queued as it is too when every pushed branch contains the one below it and the
    top merges cleanly with master. Otherwise it is synced with `gh stack rebase` and pushed, in
    the worktree that has its branch checked out (the push re-runs its checks, so the label
    goes on after it). Only the top PR of the stack is labelled.

This command never waits.

Exit codes: 0 = every PR queued; 1 = a PR is not shippable or a git/gh step failed;
            2 = usage, auth or config error.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from itertools import pairwise
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from gaia_gh import eprint, exit_code, parse_repo
from lib.github import GitHub, GitHubError, Json, field_of, records, text_of
from mutation import is_mutation_target
from pr_comments import fetch_threads
from pr_conflicts import BASE_BRANCH, git, merge_onto

DEFAULT_TIMEOUT_S = 45
MAX_FILES = 50
QUEUE_LABEL = "merge-queue"
REMOTE = "origin"
DASHBOARD_URL = "https://mq.heygaia.io/repo/github/{owner}/{name}/pr/{number}"
TITLE_PATTERN = re.compile(
    r"^(feat|fix|chore|docs|style|refactor|perf|test|build|ci|revert)(\([\w\-\.]+\))?: .+"
)
GH_STACK_REBASE_CONFLICT = 3
CONFLICTING = "CONFLICTING"
#: A mutation shard's check; plain "mutation" is the job a run skipped.
MUTATION_CHECK = "mutation ("

PR_QUERY = """
query($owner:String!,$name:String!,$number:Int!){
  repository(owner:$owner,name:$name){ pullRequest(number:$number){
    number url title state isDraft mergeable headRefName headRefOid baseRefName changedFiles
    files(first: 100){ nodes{ path changeType } }
    stack{ number entries(first: 100){ nodes{ pullRequest{ number state } } } }
  } } }
"""


class ShipError(Exception):
    """A PR that cannot ship; main prints why and exits with code."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PrState:
    number: int
    url: str
    title: str
    state: str
    is_draft: bool
    mergeable: str
    head: str
    head_sha: str
    base: str
    changed_files: int
    in_stack: bool
    unresolved_threads: int
    # The changed modules CI mutates, among its first 100 files.
    mutated: tuple[str, ...]
    # The other open PRs of its native gh stack: GitHub's stack merge needs every one mergeable.
    stack_members: tuple[int, ...] = ()

    @property
    def stacked(self) -> bool:
        return self.in_stack or self.base != BASE_BRANCH


@dataclass(frozen=True)
class Repo:
    owner: str
    name: str
    github: GitHub

    def labels_path(self, number: int) -> str:
        return f"repos/{self.owner}/{self.name}/issues/{number}/labels"

    def dashboard(self, number: int) -> str:
        return DASHBOARD_URL.format(owner=self.owner, name=self.name, number=number)


def read_pr(repo: Repo, number: int) -> PrState:
    variables = {"owner": repo.owner, "name": repo.name, "number": number}
    data = repo.github.graphql(PR_QUERY, variables)
    pr = field_of(field_of(data, "repository", dict), "pullRequest", dict)
    threads, _, truncated = fetch_threads(repo.github, repo.owner, repo.name, number, quiet=True)
    if truncated:
        raise ShipError(f"#{number} has too many review threads to read; check `mise pr:comments`")
    return PrState(
        number=number,
        url=field_of(pr, "url", str),
        title=field_of(pr, "title", str),
        state=field_of(pr, "state", str),
        is_draft=field_of(pr, "isDraft", bool),
        mergeable=field_of(pr, "mergeable", str),
        head=field_of(pr, "headRefName", str),
        head_sha=field_of(pr, "headRefOid", str),
        base=field_of(pr, "baseRefName", str),
        changed_files=field_of(pr, "changedFiles", int),
        in_stack=isinstance(pr.get("stack"), dict),
        unresolved_threads=sum(1 for thread in threads if not thread.get("isResolved")),
        mutated=mutated_modules(pr),
        stack_members=open_stack_members(pr, number),
    )


def mutated_modules(pr: Json) -> tuple[str, ...]:
    files = records(field_of(pr, "files", dict), "nodes")
    kept = (field_of(f, "path", str) for f in files if f.get("changeType") != "DELETED")
    return tuple(path for path in kept if is_mutation_target(path))


def open_stack_members(pr: Json, number: int) -> tuple[int, ...]:
    stack = pr.get("stack")
    if not isinstance(stack, dict):
        return ()
    members = []
    for entry in field_of(field_of(stack, "entries", dict), "nodes", list):
        member = field_of(entry, "pullRequest", dict)
        if field_of(member, "state", str) == "OPEN" and field_of(member, "number", int) != number:
            members.append(field_of(member, "number", int))
    return tuple(members)


def refuse_unshippable(pr: PrState) -> None:
    if pr.state != "OPEN":
        raise ShipError(f"#{pr.number} is {pr.state.lower()}, not open")
    if pr.is_draft:
        raise ShipError(f"#{pr.number} is a draft; mark it ready for review first")
    if pr.unresolved_threads:
        raise ShipError(
            f"#{pr.number} has {pr.unresolved_threads} unresolved review thread(s): "
            f"`mise pr:comments {pr.number}`"
        )
    if not TITLE_PATTERN.match(pr.title):
        raise ShipError(
            f"#{pr.number} title {pr.title!r} is not a conventional commit "
            f"(`type(scope): subject`), which master's ruleset requires"
        )
    if pr.changed_files > MAX_FILES:
        print(
            f"pr:ship: warning: #{pr.number} changes {pr.changed_files} files; a stack of PRs under "
            f"{MAX_FILES} files each lands, reviews and reverts more safely (gh stack)",
            file=sys.stderr,
            flush=True,
        )


def refuse_conflicting(pr: PrState) -> None:
    if pr.mergeable == CONFLICTING:
        raise ShipError(
            f"#{pr.number} conflicts with {BASE_BRANCH}: merge {REMOTE}/{BASE_BRANCH} into "
            f"{pr.head}, push, then rerun"
        )


def checked(proc: subprocess.CompletedProcess[str], what: str) -> str:
    if proc.returncode != 0:
        raise ShipError(f"{what} failed: {(proc.stderr or proc.stdout).strip()}")
    return proc.stdout.strip()


def gh_stack(args: list[str], cwd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["gh", "stack", *args], capture_output=True, text=True, check=False, cwd=cwd
    )


def worktree_of(branch: str, cwd: str | None = None) -> str:
    """Return the path of the worktree that has the branch checked out."""
    listing = checked(git(["worktree", "list", "--porcelain"], cwd), "git worktree list")
    path = ""
    for line in listing.splitlines():
        if line.startswith("worktree "):
            path = line.removeprefix("worktree ")
        elif line == f"branch refs/heads/{branch}":
            return path
    raise ShipError(f"no worktree has {branch} checked out; check it out first")


def stack_branches(pr: PrState, tree: str) -> list[str]:
    """Return the stack's open branches, bottom first; refuse a PR that is not the stack's top."""
    view = checked(gh_stack(["view", "--json"], tree), "gh stack view --json")
    branches = field_of(json.loads(view), "branches", list)
    if not branches:
        raise ShipError(f"#{pr.number}: gh stack reports no branches in its stack")
    top = branches[-1]
    if top.get("name") != pr.head:
        top_pr = (top.get("pr") or {}).get("number")
        raise ShipError(
            f"#{pr.number} is not the top of its stack; ship the top PR "
            f"({f'#{top_pr}' if top_pr else top.get('name')}) instead"
        )
    return [text_of(branch, "name") for branch in branches if not branch.get("isMerged")]


def in_order(branches: list[str], tree: str) -> bool:
    """Whether every pushed branch contains the one below it and the top merges cleanly with master.

    A rebase would replay a branch that merged master in commit by commit, conflicts included.
    """
    checked(git(["fetch", "--quiet", REMOTE, BASE_BRANCH, *branches], tree), "git fetch")
    pushed = [f"{REMOTE}/{branch}" for branch in branches]
    contained = (
        git(["merge-base", "--is-ancestor", below, above], tree).returncode == 0
        for below, above in pairwise(pushed)
    )
    return all(contained) and not merge_onto(f"{REMOTE}/{BASE_BRANCH}", pushed[-1], tree).conflicts


def rebase_stack(pr: PrState, tree: str) -> None:
    """Rebase the stack onto master in its worktree and push it."""
    rebase = gh_stack(["rebase", "--remote", REMOTE], tree)
    if rebase.returncode == GH_STACK_REBASE_CONFLICT:
        raise ShipError(
            f"#{pr.number}'s stack conflicts with {BASE_BRANCH}: resolve it in {tree} "
            f"(`gh stack rebase --continue`), or abort and merge {REMOTE}/{BASE_BRANCH} into the "
            f"bottom branch and each branch into the one above, push, then rerun"
        )
    checked(rebase, "gh stack rebase")
    checked(gh_stack(["push", "--remote", REMOTE], tree), "gh stack push")


def ship_one(repo: Repo, pr: PrState, cwd: str | None = None) -> None:
    if pr.stacked:
        tree = worktree_of(pr.head, cwd)
        if not in_order(stack_branches(pr, tree), tree):
            rebase_stack(pr, tree)
    repo.github.post(repo.labels_path(pr.number), {"labels": [QUEUE_LABEL]})


def mutation_passed(repo: Repo, sha: str) -> bool:
    """Whether every mutation shard of one run on this commit passed."""
    path = f"repos/{repo.owner}/{repo.name}/commits/{sha}/check-runs?per_page=100"
    suites: dict[int, list[str]] = {}
    for check in repo.github.each(path, "check_runs"):
        if field_of(check, "name", str).startswith(MUTATION_CHECK):
            suite = field_of(field_of(check, "check_suite", dict), "id", int)
            suites.setdefault(suite, []).append(text_of(check, "conclusion"))
    return any(set(conclusions) == {"success"} for conclusions in suites.values())


def warn_unproven(repo: Repo, pr: PrState) -> None:
    if not pr.mutated or mutation_passed(repo, pr.head_sha):
        return
    print(
        f"pr:ship: warning: #{pr.number} changes {len(pr.mutated)} module(s) the queue mutation-tests "
        f"({', '.join(pr.mutated[:3])}{', ...' if len(pr.mutated) > 3 else ''}), and no mutation run "
        f"on GitHub has passed for its commit {pr.head_sha[:9]}. If the queue finds a survivor, it "
        f"ejects the PR and every PR in the batch is tested again. Find out first:\n"
        f"  gh workflow run ci.yml --ref {pr.head} -f base={pr.base} -f only='[\"mutation\"]'",
        file=sys.stderr,
        flush=True,
    )


def ship(repo: Repo, numbers: list[int], cwd: str | None = None) -> None:
    prs = [read_pr(repo, number) for number in numbers]
    # Every PR is checked before any is touched, so a refusal on the last one costs nothing.
    # A stack lands through GitHub's stack merge, which refuses the whole stack when any
    # member is not mergeable (an unresolved thread on #2316 sank #2319's landed batch).
    for pr in prs:
        refuse_unshippable(pr)
        if not pr.stacked:
            refuse_conflicting(pr)
        for member in pr.stack_members:
            refuse_unshippable(read_pr(repo, member))
    for pr in prs:
        ship_one(repo, pr, cwd)
        print(f"queued: {pr.url} — dashboard {repo.dashboard(pr.number)}", flush=True)
    # After the labels, so a failure to read the checks never keeps a PR out of the queue.
    for pr in prs:
        warn_unproven(repo, pr)


def positive_int(raw: str) -> int:
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be >= 1")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Label PRs for gitea-mq (a stack out of order is rebased and pushed first), then exit."
    )
    parser.add_argument("prs", nargs="+", type=positive_int, metavar="PR", help="PR numbers")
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
        ship(Repo(owner, name, github), args.prs)
    except (GitHubError, ShipError) as err:
        code = exit_code(err) if isinstance(err, GitHubError) else err.code
        eprint(f"pr:ship: {err}")
        return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
