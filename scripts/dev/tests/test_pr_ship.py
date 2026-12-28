"""`mise pr:ship` — label PRs for gitea-mq, syncing a stack first (scripts/dev/pr_ship.py).

Git runs for real against a throwaway origin and clone in tmp_path. GitHub is
scripts/ci/tests/github_fake.py's local server; `gh stack`, which is not installed in CI,
is replaced at its one boundary, pr_ship.gh_stack. Nothing here touches a real PR.
"""

from __future__ import annotations

from collections.abc import Iterator
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ci" / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from github_fake import FakeGitHub, Reply, Request, serve
import pr_ship

BRANCH = "feat/thing"
SHA = "5fd0c1a2b3c4d5e6f708192a3b4c5d6e7f809102"
MODULE = "apps/api/app/services/thing.py"
LABELS_PATH = "/repos/o/r/issues/7/labels"
URL = "https://github.com/o/r/pull/7"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def sh(*cmd: str, cwd: Path) -> str:
    proc = subprocess.run(
        cmd, cwd=cwd, capture_output=True, text=True, check=True, env={**GIT_ENV, **_base_env()}
    )
    return proc.stdout.strip()


def _base_env() -> dict[str, str]:
    return {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp")}


def commit_file(repo: Path, name: str, text: str, message: str) -> None:
    (repo / name).write_text(text)
    sh("git", "add", name, cwd=repo)
    sh("git", "commit", "-m", message, cwd=repo)


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Clone onto BRANCH (three commits, pushed) while origin master moves on."""
    origin, work, other = tmp_path / "origin.git", tmp_path / "work", tmp_path / "other"
    sh("git", "init", "--bare", "-b", "master", str(origin), cwd=tmp_path)
    sh("git", "clone", str(origin), str(work), cwd=tmp_path)
    sh("git", "checkout", "-b", "master", cwd=work)
    commit_file(work, "base.txt", "base\n", "chore: base")
    sh("git", "push", "origin", "master", cwd=work)
    sh("git", "checkout", "-b", BRANCH, cwd=work)
    for n in range(3):
        commit_file(work, f"f{n}.txt", f"{n}\n", f"wip {n}")
    sh("git", "push", "origin", BRANCH, cwd=work)
    sh("git", "clone", str(origin), str(other), cwd=tmp_path)
    commit_file(other, "master-moved.txt", "m\n", "chore: master moves")
    sh("git", "push", "origin", "master", cwd=other)
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(work)
    return work


def pr_node(**overrides: Any) -> dict[str, Any]:
    node = {
        "number": 7,
        "url": URL,
        "title": "feat(api): add the thing",
        "state": "OPEN",
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "headRefName": BRANCH,
        "headRefOid": SHA,
        "files": {"nodes": [{"path": "f0.txt", "changeType": "ADDED"}]},
        "baseRefName": "master",
        "changedFiles": 3,
        "stack": None,
    }
    return {**node, **overrides}


class GitHubStub:
    def __init__(
        self,
        node: dict[str, Any],
        unresolved: int = 0,
        member_unresolved: dict[int, int] | None = None,
    ) -> None:
        self.node = node
        self.unresolved = unresolved
        # Unresolved threads on other PRs of the stack, by number.
        self.member_unresolved = member_unresolved or {}

    def respond(self, req: Request) -> Reply:
        body = req.body if isinstance(req.body, dict) else {}
        query = body.get("query", "")
        number = int((body.get("variables") or {}).get("number", 7))
        if "reviewThreads" in query:
            open_threads = self.member_unresolved.get(number, self.unresolved if number == 7 else 0)
            nodes = [{"isResolved": True}] + [{"isResolved": False}] * open_threads
            threads = {"pageInfo": {"hasNextPage": False}, "nodes": nodes}
            pr: dict[str, Any] = {"reviewThreads": threads}
        elif "pullRequest" in query:
            pr = self.node
        else:
            return Reply(body={})
        return Reply(body={"data": {"repository": {"pullRequest": pr}}})


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGitHub]:
    with serve() as fake_api:
        fake_api.point_client(monkeypatch)
        fake_api.on("POST", ".*", Reply(body={}))
        fake_api.on("DELETE", ".*", Reply(body={}))
        monkeypatch.setattr(pr_ship, "parse_repo", lambda: ("o", "r"))
        yield fake_api


def serve_pr(api: FakeGitHub, node: dict[str, Any] | None = None, unresolved: int = 0) -> None:
    api.on("POST", "graphql", responder=GitHubStub(node or pr_node(), unresolved).respond)


def labelled(api: FakeGitHub) -> bool:
    return any(r.method == "POST" and r.path == LABELS_PATH for r in api.requests)


def labels_posted(api: FakeGitHub) -> list[list[str]]:
    return [r.body["labels"] for r in api.requests if r.method == "POST" and r.path == LABELS_PATH]


def log(repo: Path, ref: str) -> list[str]:
    return sh("git", "log", "--format=%s", ref, cwd=repo).splitlines()


def test_a_pr_is_queued_as_it_is_with_no_merge_squash_or_push(
    repos: Path, api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: ship merged master and pushed, so every check re-ran (~8 min) before the PR could enter a batch."""
    serve_pr(api)
    head = sh("git", "rev-parse", "HEAD", cwd=repos)
    remote = sh("git", "rev-parse", f"origin/{BRANCH}", cwd=repos)
    assert pr_ship.main(["7"]) == 0
    assert labels_posted(api) == [["merge-queue"]]
    assert sh("git", "rev-parse", "HEAD", cwd=repos) == head
    sh("git", "fetch", "origin", cwd=repos)
    assert sh("git", "rev-parse", f"origin/{BRANCH}", cwd=repos) == remote, "nothing is pushed"
    assert capsys.readouterr().out.strip() == (
        f"queued: {URL} — dashboard https://mq.heygaia.io/repo/github/o/r/pr/7"
    )


def test_a_pr_that_conflicts_with_master_is_refused_with_the_fix(
    repos: Path, api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    serve_pr(api, pr_node(mergeable="CONFLICTING"))
    assert pr_ship.main(["7"]) == 1
    err = capsys.readouterr().err
    assert "#7 conflicts with master: merge origin/master into feat/thing, push, then rerun" in err
    assert not labelled(api)


def test_a_pr_whose_mergeability_github_has_not_computed_yet_is_queued(
    repos: Path, api: FakeGitHub
) -> None:
    serve_pr(api, pr_node(mergeable="UNKNOWN"))
    assert pr_ship.main(["7"]) == 0
    assert labels_posted(api) == [["merge-queue"]]


@pytest.mark.parametrize(
    ("node", "unresolved", "reason"),
    [
        (pr_node(isDraft=True), 0, "#7 is a draft"),
        (pr_node(), 2, "#7 has 2 unresolved review thread(s)"),
        (pr_node(title="Add the thing"), 0, "is not a conventional commit"),
        (pr_node(title="feat(api) add the thing"), 0, "is not a conventional commit"),
        (pr_node(state="MERGED"), 0, "#7 is merged, not open"),
    ],
)
def test_an_unshippable_pr_is_refused_before_anything_is_touched(
    repos: Path,
    api: FakeGitHub,
    capsys: pytest.CaptureFixture[str],
    node: dict[str, Any],
    unresolved: int,
    reason: str,
) -> None:
    serve_pr(api, node, unresolved)
    head = sh("git", "rev-parse", "HEAD", cwd=repos)
    assert pr_ship.main(["7"]) == 1
    assert reason in capsys.readouterr().err
    assert not labelled(api)
    assert sh("git", "rev-parse", "HEAD", cwd=repos) == head


def test_a_big_pr_ships_with_a_warning_to_stack_it(
    repos: Path, api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: refusing over 50 files pushed #2201 (318 files) off pr:ship onto a hand-made label."""
    serve_pr(api, pr_node(changedFiles=318))
    assert pr_ship.main(["7"]) == 0
    assert "warning: #7 changes 318 files" in capsys.readouterr().err
    assert labelled(api)


def changes(*files: tuple[str, str]) -> dict[str, Any]:
    nodes = [{"path": path, "changeType": kind} for path, kind in files]
    return pr_node(files={"nodes": nodes})


def serve_checks(api: FakeGitHub, *checks: tuple[int, str, str | None]) -> None:
    runs = [
        {"name": name, "conclusion": conclusion, "check_suite": {"id": suite}}
        for suite, name, conclusion in checks
    ]
    api.on("GET", f"/repos/o/r/commits/{SHA}/check-runs$", Reply(body={"check_runs": runs}))


@pytest.mark.parametrize(
    "checks",
    [
        [],
        [(1, "mutation", "skipped"), (1, "quality-gate", "success")],
        [(2, "mutation (shard 1/1 (2 modules))", None)],
        [(2, "mutation (shard 1/2)", "success"), (2, "mutation (shard 2/2)", "failure")],
        [(3, "gitea-mq/mutation (shard 1/1)", "success")],
    ],
    ids=["no-checks", "push-checks-only", "still-running", "one-shard-failed", "a-batchs-run"],
)
def test_a_changed_module_no_mutation_run_has_passed_ships_with_a_warning(
    repos: Path,
    api: FakeGitHub,
    capsys: pytest.CaptureFixture[str],
    checks: list[tuple[int, str, str | None]],
) -> None:
    """Eight PRs were ejected for survivors in one night, each restarting everyone's batch."""
    serve_pr(api, changes((MODULE, "MODIFIED")))
    serve_checks(api, *checks)
    assert pr_ship.main(["7"]) == 0
    assert labelled(api)
    err = capsys.readouterr().err
    assert f"warning: #7 changes 1 module(s) the queue mutation-tests ({MODULE})" in err
    assert f"""gh workflow run ci.yml --ref {BRANCH} -f base=master -f only='["mutation"]'""" in err


def test_one_fully_passed_mutation_run_is_proof_whatever_an_earlier_one_said(
    repos: Path, api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    serve_pr(api, changes((MODULE, "MODIFIED")))
    serve_checks(
        api,
        (1, "mutation (shard 1/1)", "failure"),
        (2, "mutation (shard 1/2)", "success"),
        (2, "mutation (shard 2/2)", "success"),
    )
    assert pr_ship.main(["7"]) == 0
    assert capsys.readouterr().err == ""


def test_a_pr_that_changes_no_mutated_module_is_not_asked_for_a_run(
    repos: Path, api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    serve_pr(
        api,
        changes(
            (MODULE, "DELETED"),
            ("apps/api/tests/unit/test_thing.py", "ADDED"),
            ("apps/web/src/app/page.tsx", "MODIFIED"),
        ),
    )
    assert pr_ship.main(["7"]) == 0
    assert capsys.readouterr().err == ""
    assert not any("check-runs" in r.path for r in api.requests)


def test_a_pr_stays_queued_when_its_checks_cannot_be_read(repos: Path, api: FakeGitHub) -> None:
    serve_pr(api, changes((MODULE, "MODIFIED")))
    assert pr_ship.main(["7"]) != 0
    assert labelled(api)


def test_a_refusal_on_a_later_pr_stops_before_the_first_is_labelled(
    repos: Path, api: FakeGitHub
) -> None:
    def respond(req: Request) -> Reply:
        body = req.body if isinstance(req.body, dict) else {}
        number = body.get("variables", {}).get("number")
        node = pr_node() if number == 7 else pr_node(number=8, isDraft=True)
        return GitHubStub(node).respond(req)

    api.on("POST", "graphql", responder=respond)
    assert pr_ship.main(["7", "8"]) == 1
    assert not labelled(api)


def test_a_stack_branch_nobody_has_checked_out_is_refused(
    repos: Path, api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    serve_pr(api, stacked_node() | {"headRefName": "feat/elsewhere"})
    assert pr_ship.main(["7"]) == 1
    assert "no worktree has feat/elsewhere checked out" in capsys.readouterr().err


class GhStack:
    """Stands in for `gh stack`, recording each call and whether the PR was labelled by then."""

    def __init__(
        self, api: FakeGitHub, branches: list[dict[str, Any]], rebase_code: int = 0
    ) -> None:
        self.api, self.branches, self.rebase_code = api, branches, rebase_code
        self.calls: list[tuple[list[str], bool]] = []

    def __call__(self, args: list[str], cwd: str) -> subprocess.CompletedProcess[str]:
        self.calls.append((args, labelled(self.api)))
        out = json.dumps({"branches": self.branches}) if args[0] == "view" else ""
        code = self.rebase_code if args[0] == "rebase" else 0
        return subprocess.CompletedProcess(args, code, out, "stack stderr")


def stacked_node() -> dict[str, Any]:
    entries = [{"pullRequest": {"number": n, "state": "OPEN"}} for n in (6, 7)]
    return pr_node(baseRefName="feat/below", stack={"number": 3, "entries": {"nodes": entries}})


def test_a_stack_whose_lower_pr_has_unresolved_threads_is_refused_before_anything_is_touched(
    repos: Path, api: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression: #2319's stack passed its batch, then GitHub's stack merge refused #2316's open threads."""
    api.on(
        "POST", "graphql", responder=GitHubStub(stacked_node(), member_unresolved={6: 3}).respond
    )
    head = sh("git", "rev-parse", "HEAD", cwd=repos)
    assert pr_ship.main(["7"]) == 1
    assert "#6 has 3 unresolved review thread(s)" in capsys.readouterr().err
    assert not labelled(api)
    assert sh("git", "rev-parse", "HEAD", cwd=repos) == head


def push_below(repo: Path, start: str) -> None:
    """Push feat/below, the branch under BRANCH, from start plus one commit."""
    sh("git", "checkout", "-b", "feat/below", start, cwd=repo)
    commit_file(repo, "below.txt", "below\n", "feat: below")
    sh("git", "push", "origin", "feat/below", cwd=repo)
    sh("git", "checkout", BRANCH, cwd=repo)


def test_a_stack_already_in_order_is_queued_as_it_is(
    repos: Path, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a stack kept up to date with merges was replayed commit by commit and conflicted."""
    push_below(repos, "master")
    sh("git", "merge", "--no-edit", "feat/below", cwd=repos)
    sh("git", "push", "origin", BRANCH, cwd=repos)
    serve_pr(api, stacked_node())
    stack = GhStack(api, [{"name": "feat/below"}, {"name": BRANCH, "pr": {"number": 7}}])
    monkeypatch.setattr(pr_ship, "gh_stack", stack)
    assert pr_ship.main(["7"]) == 0
    assert stack.calls == [(["view", "--json"], False)]
    assert labels_posted(api) == [["merge-queue"]]


def test_a_landed_branch_of_a_stack_is_not_asked_to_be_in_order(
    repos: Path, api: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve_pr(api, stacked_node())
    stack = GhStack(api, [{"name": "feat/landed", "isMerged": True}, {"name": BRANCH}])
    monkeypatch.setattr(pr_ship, "gh_stack", stack)
    assert pr_ship.main(["7"]) == 0
    assert stack.calls == [(["view", "--json"], False)]


def test_a_stack_out_of_order_is_rebased_not_squashed_and_only_its_top_pr_is_labelled(
    repos: Path,
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    push_below(repos, "master")
    serve_pr(api, stacked_node())
    stack = GhStack(api, [{"name": "feat/below"}, {"name": BRANCH, "pr": {"number": 7}}])
    monkeypatch.setattr(pr_ship, "gh_stack", stack)
    head = sh("git", "rev-parse", "HEAD", cwd=repos)
    assert pr_ship.main(["7"]) == 0
    assert stack.calls == [
        (["view", "--json"], False),
        (["rebase", "--remote", "origin"], False),
        (["push", "--remote", "origin"], False),
    ], "rebase locally, push, then label"
    assert labels_posted(api) == [["merge-queue"]]
    assert sh("git", "rev-parse", "HEAD", cwd=repos) == head, "a stack is never squashed here"
    assert capsys.readouterr().out.startswith(f"queued: {URL}")


def test_a_pr_below_the_top_of_its_stack_is_refused(
    repos: Path,
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    entries = [{"pullRequest": {"number": n, "state": "OPEN"}} for n in (7, 9)]
    serve_pr(api, pr_node(stack={"number": 3, "entries": {"nodes": entries}}))
    stack = GhStack(api, [{"name": BRANCH}, {"name": "feat/above", "pr": {"number": 9}}])
    monkeypatch.setattr(pr_ship, "gh_stack", stack)
    assert pr_ship.main(["7"]) == 1
    assert "not the top of its stack; ship the top PR (#9) instead" in capsys.readouterr().err
    assert not labelled(api)


def test_a_stack_that_conflicts_with_master_says_so_and_pushes_nothing(
    repos: Path,
    api: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    commit_file(repos, "master-moved.txt", "ours\n", "feat: same file as master")
    sh("git", "push", "origin", BRANCH, cwd=repos)
    serve_pr(api, stacked_node())
    stack = GhStack(api, [{"name": BRANCH}], rebase_code=3)
    monkeypatch.setattr(pr_ship, "gh_stack", stack)
    assert pr_ship.main(["7"]) == 1
    assert "stack conflicts with master" in capsys.readouterr().err
    assert [args[0] for args, _ in stack.calls] == ["view", "rebase"]
    assert not labelled(api)
