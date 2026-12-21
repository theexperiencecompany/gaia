#!/usr/bin/env python3
"""mise test:remote <test file> [...] — run API test files on GitHub Actions with CI's real services.

For a machine that cannot run integration tests. Dispatches test-remote.yml on this
branch's pushed head, waits for that exact run (found by a dispatch id in its run
name, never "the latest run"), then prints one result line and the failing tests
from the verdict the run uploaded. The services, Chromium and plugins are the
integration slice's own, so a result here is what CI would say.

Refuses a detached HEAD, a branch with no upstream, and one with unpushed commits:
the run tests what GitHub has, so a local-only commit would be silently untested.
Uncommitted edits are not tested either, and are listed.

Exit codes: 0 = the tests passed; 1 = they failed or the run did not finish;
            2 = usage, auth or config error.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from pathlib import Path
import subprocess
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from ci_remote import Repo, Verdict, fetch_run_verdicts
from gaia_gh import current_branch, eprint, exit_code, parse_repo
from lib.github import GitHub, GitHubError, Json, records

WORKFLOW_FILE = "test-remote.yml"
VERDICT_LANE = "test-python/test-remote"
DISPATCH_TIMEOUT_S = 120
POLL_INTERVAL_S = 5
RUN_TIMEOUT_S = 40 * 60
FINISHED = "completed"
DEFAULT_TIMEOUT_S = 45
FAILURES_SHOWN = 30


class TestRemoteError(Exception):
    __test__ = False

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Head:
    branch: str
    sha: str


def git(*args: str) -> str:
    proc = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise TestRemoteError(f"git {' '.join(args)} failed: {proc.stderr.strip()}", 2)
    return proc.stdout.strip()


def pushed_head() -> Head:
    """Return the branch's head, refusing one GitHub does not have."""
    branch = current_branch()
    upstream = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if upstream.returncode != 0:
        raise TestRemoteError(f"{branch} has no upstream: `git push -u origin {branch}` first", 2)
    git("fetch", "--quiet", upstream.stdout.strip().split("/", 1)[0])
    ahead = git("rev-list", "--count", "@{u}..HEAD")
    if ahead != "0":
        raise TestRemoteError(f"{branch} has {ahead} unpushed commit(s): `git push` first", 2)
    return Head(branch, git("rev-parse", "HEAD"))


def dispatch(repo: Repo, head: Head, files: str) -> str:
    dispatch_id = uuid.uuid4().hex[:12]
    repo.github.post(
        repo.api(f"actions/workflows/{WORKFLOW_FILE}/dispatches"),
        {
            "ref": head.branch,
            "inputs": {"ref": head.sha, "files": files, "dispatch_id": dispatch_id},
        },
    )
    return dispatch_id


def find_run(repo: Repo, head: Head, dispatch_id: str) -> Json:
    """Return the run this dispatch created: the one whose name carries its id."""
    path = repo.api(
        f"actions/workflows/{WORKFLOW_FILE}/runs?event=workflow_dispatch&per_page=30"
        f"&branch={head.branch}"
    )
    deadline = time.monotonic() + DISPATCH_TIMEOUT_S
    while time.monotonic() < deadline:
        for run in records(repo.github.get(path), "workflow_runs"):
            if dispatch_id in str(run.get("display_title", "")):
                return run
        time.sleep(POLL_INTERVAL_S)
    raise TestRemoteError(
        f"no run named for dispatch {dispatch_id} appeared in {DISPATCH_TIMEOUT_S}s"
    )


def wait_for(repo: Repo, run: Json) -> Json:
    path = repo.api(f"actions/runs/{run['id']}")
    deadline = time.monotonic() + RUN_TIMEOUT_S
    while time.monotonic() < deadline:
        current = repo.github.get(path)
        if current.get("status") == FINISHED:
            return current
        time.sleep(POLL_INTERVAL_S)
    raise TestRemoteError(f"run {run['html_url']} did not finish in {RUN_TIMEOUT_S // 60} minutes")


def failing_lines(verdict: Verdict) -> list[str]:
    lines: list[str] = []
    for finding in verdict.get("findings", [])[:FAILURES_SHOWN]:
        where = (
            f"{finding.get('file', '')}:{finding.get('line', '')} " if finding.get("file") else ""
        )
        lines.append(f"  {where}{finding.get('message', '')}")
        if detail := str(finding.get("detail", "")).strip():
            lines.extend(f"      {row}" for row in detail.splitlines()[-6:])
    hidden = len(verdict.get("findings", [])) - FAILURES_SHOWN
    if hidden > 0:
        lines.append(f"  ... and {hidden} more (see the run)")
    return lines


def report(repo: Repo, head: Head, run: Json, started: float) -> int:
    elapsed = int(time.monotonic() - started)
    took = f"{elapsed // 60}m{elapsed % 60:02d}s"
    verdicts = [
        v for v in fetch_run_verdicts(repo, int(run["id"])) if v.get("lane") == VERDICT_LANE
    ]
    verdict = verdicts[0] if verdicts else None
    conclusion = str(run.get("conclusion"))
    passed = conclusion == "success" and (
        verdict is None or verdict.get("status") in {"pass", "skip"}
    )
    summary = verdict.get("summary", "") if verdict else f"run {conclusion}, no verdict uploaded"
    print(
        f"test:remote {'PASS' if passed else 'FAIL'} {head.sha[:8]} in {took} - {summary} - {run['html_url']}"
    )
    if verdict and not passed:
        print("\n".join(failing_lines(verdict)))
    return 0 if passed else 1


def run_remote(repo: Repo, files: str) -> int:
    head = pushed_head()
    dirty = git("status", "--porcelain", "--untracked-files=no")
    if dirty:
        eprint("test:remote: uncommitted changes are NOT tested (the run sees the pushed head):")
        eprint(dirty)
    started = time.monotonic()
    dispatch_id = dispatch(repo, head, files)
    eprint(f"test:remote: dispatched {dispatch_id} for {head.branch}@{head.sha[:8]}")
    run = find_run(repo, head, dispatch_id)
    eprint(f"test:remote: {run['html_url']}")
    return report(repo, head, wait_for(repo, run), started)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mise test:remote", description=__doc__)
    parser.add_argument("files", nargs="*", help="test files or directories under apps/api/tests")
    parser.add_argument(
        "--timeout", type=int, default=DEFAULT_TIMEOUT_S, help="per API call, seconds"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if not args.files:
            raise TestRemoteError("usage: mise test:remote <test file> [...]", 2)
        owner, name = parse_repo()
        github = replace(GitHub.from_env(), timeout=float(args.timeout))
        return run_remote(Repo(owner, name, args.timeout, github), " ".join(args.files))
    except TestRemoteError as err:
        eprint(f"test:remote: {err}")
        return err.code
    except GitHubError as err:
        eprint(f"test:remote: {err}")
        return exit_code(err)


if __name__ == "__main__":
    sys.exit(main())
