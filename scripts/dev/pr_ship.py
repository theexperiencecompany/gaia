#!/usr/bin/env python3
"""mise pr:ship <PR> [<PR> ...] — hand PRs to gitea-mq, the merge queue that lands them on master.

gitea-mq enqueues a PR when it carries the `merge-queue` label, waits for the PR's own
required checks, tests up to five queued PRs together on a batch branch and fast-forwards
master to it, so a PR's branch commits land as they are. An ejected PR gets a comment from
gitea-mq. Each PR is refused when it is not open, a draft, has unresolved review threads,
a title the master ruleset rejects, or more than MAX_FILES changed files. Then:

  - a PR on master is merged with origin/master (plain merge, never a rebase) and squashed to one
    commit `<title> (#<N>)` on top of it, in the worktree that has its branch checked out;
  - a PR in a gh stack is synced with `gh stack rebase`, never squashed (GitHub's stack merge
    squashes), and only the top PR of the stack is labelled.

Two labels, in order: `shipping` before the push, so the push's CI run sees it and runs
mutation (its metadata.ci `label`); `merge-queue` only after the push, so gitea-mq waits for
the new commit's checks instead of queueing the old one and dropping the PR when the push
lands. This command never waits.

Exit codes: 0 = every PR queued; 1 = a PR is not shippable or a git/gh step failed;
            2 = usage, auth or config error.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from gaia_gh import eprint, exit_code, parse_repo
from lib.github import GitHub, GitHubError, Json, field_of
from pr_comments import fetch_threads
from pr_conflicts import BASE_BRANCH, git

DEFAULT_TIMEOUT_S = 45
MAX_FILES = 50
QUEUE_LABEL = "merge-queue"
# Turns mutation on for the push's CI run (tools/ci/project.json, test-mutation's `label`).
SHIP_LABEL = "shipping"
REMOTE = "origin"
DASHBOARD_URL = "https://mq.heygaia.io/repo/github/{owner}/{name}/pr/{number}"
TITLE_PATTERN = re.compile(
    r"^(feat|fix|chore|docs|style|refactor|perf|test|build|ci|revert)(\([\w\-\.]+\))?: .+"
)
GH_STACK_REBASE_CONFLICT = 3

PR_QUERY = """
query($owner:String!,$name:String!,$number:Int!){
  repository(owner:$owner,name:$name){ pullRequest(number:$number){
    number url title body state isDraft headRefName baseRefName changedFiles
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
    body: str
    state: str
    is_draft: bool
    head: str
    base: str
    changed_files: int
    in_stack: bool
    unresolved_threads: int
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
        body=pr.get("body") or "",
        state=field_of(pr, "state", str),
        is_draft=field_of(pr, "isDraft", bool),
        head=field_of(pr, "headRefName", str),
        base=field_of(pr, "baseRefName", str),
        changed_files=field_of(pr, "changedFiles", int),
        in_stack=isinstance(pr.get("stack"), dict),
        unresolved_threads=sum(1 for thread in threads if not thread.get("isResolved")),
        stack_members=open_stack_members(pr, number),
    )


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


def first_paragraph(body: str) -> str:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body.strip()) if p.strip()]
    return paragraphs[0] if paragraphs else ""


def squash_message(pr: PrState) -> str:
    subject = f"{pr.title} (#{pr.number})"
    paragraph = first_paragraph(pr.body)
    return f"{subject}\n\n{paragraph}" if paragraph else subject


def squash_onto_master(pr: PrState, tree: str) -> str:
    """Merge origin/master into the branch, squash it to one commit on top; return origin/<branch>'s sha."""
    checked(git(["fetch", REMOTE], tree), "git fetch")
    if checked(git(["status", "--porcelain"], tree), "git status"):
        raise ShipError(f"{tree} has uncommitted changes; commit or discard them first")
    remote_head = checked(git(["rev-parse", f"{REMOTE}/{pr.head}"], tree), "git rev-parse")
    if git(["merge-base", "--is-ancestor", remote_head, "HEAD"], tree).returncode != 0:
        raise ShipError(f"{pr.head} is behind {REMOTE}/{pr.head}; pull it into {tree} first")
    merge = git(["merge", "--no-edit", f"{REMOTE}/{BASE_BRANCH}"], tree)
    if merge.returncode != 0:
        files = checked(git(["diff", "--name-only", "--diff-filter=U"], tree), "git diff")
        raise ShipError(
            f"#{pr.number} conflicts with {BASE_BRANCH} in: {', '.join(files.splitlines())}; "
            f"resolve and commit the merge in {tree}, then rerun"
        )
    checked(git(["reset", "--soft", f"{REMOTE}/{BASE_BRANCH}"], tree), "git reset")
    if git(["diff", "--cached", "--quiet"], tree).returncode == 0:
        raise ShipError(f"#{pr.number} has no changes against {BASE_BRANCH}")
    checked(git(["commit", "-m", squash_message(pr)], tree), "git commit")
    return remote_head


def sync_stack(pr: PrState, tree: str) -> None:
    """Rebase the stack onto master locally; refuse a PR that is not the stack's top."""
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
    rebase = gh_stack(["rebase", "--remote", REMOTE], tree)
    if rebase.returncode == GH_STACK_REBASE_CONFLICT:
        raise ShipError(
            f"#{pr.number}'s stack conflicts with {BASE_BRANCH}: resolve it in {tree} "
            f"(`gh stack rebase --continue`), then rerun"
        )
    checked(rebase, "gh stack rebase")


def push(pr: PrState, tree: str, remote_head: str | None) -> None:
    if pr.stacked:
        checked(gh_stack(["push", "--remote", REMOTE], tree), "gh stack push")
        return
    lease = f"--force-with-lease={pr.head}:{remote_head}"
    checked(git(["push", lease, REMOTE, f"HEAD:{pr.head}"], tree), "git push")


def ship_one(repo: Repo, pr: PrState, cwd: str | None = None) -> None:
    tree = worktree_of(pr.head, cwd)
    remote_head = None
    if pr.stacked:
        sync_stack(pr, tree)
    else:
        remote_head = squash_onto_master(pr, tree)
    repo.github.post(repo.labels_path(pr.number), {"labels": [SHIP_LABEL]})
    try:
        push(pr, tree, remote_head)
    except ShipError:
        repo.github.send("DELETE", f"{repo.labels_path(pr.number)}/{SHIP_LABEL}")
        raise
    repo.github.post(repo.labels_path(pr.number), {"labels": [QUEUE_LABEL]})


def ship(repo: Repo, numbers: list[int], cwd: str | None = None) -> None:
    prs = [read_pr(repo, number) for number in numbers]
    # Every PR is checked before any is touched, so a refusal on the last one costs nothing.
    # A stack lands through GitHub's stack merge, which refuses the whole stack when any
    # member is not mergeable (an unresolved thread on #2316 sank #2319's landed batch).
    for pr in prs:
        refuse_unshippable(pr)
        for member in pr.stack_members:
            refuse_unshippable(read_pr(repo, member))
    for pr in prs:
        ship_one(repo, pr, cwd)
        print(f"queued: {pr.url} — dashboard {repo.dashboard(pr.number)}", flush=True)


def positive_int(raw: str) -> int:
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be >= 1")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Label PRs for gitea-mq, squashing or syncing them first, then exit."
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
