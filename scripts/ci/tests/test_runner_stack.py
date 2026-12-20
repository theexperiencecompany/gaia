"""runner.py stack-scope and restack, driven against a fake GitHub holding a stack.

The user's rule: a stack push runs full CI on the top PR only, while the merge
queue still tests every PR in full and no stacked PR is ever left without its
gate once it is the top or merges next. stack-scope makes a lower PR's run
DEFERRED (no lane runs, the required gate never reports, a pending status says
why); restack re-runs it in full on the PR event that makes it the top or next
to merge. Every fact it cannot read makes the run FULL.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import subprocess

from github_fake import FakeGitHub, Reply, Request, run_runner
import pytest

DEFAULT = "master"
CONTEXT = "ci / stack / deferred"


@dataclass
class Pr:
    number: int
    base: str
    head: str
    sha: str
    queued: bool = False
    fork: bool = False
    is_open: bool = True


@dataclass
class Stack:
    """master <- #1 (a) <- #2 (b) <- #3 (c); each head contains the one below it."""

    prs: list[Pr] = field(
        default_factory=lambda: [
            Pr(1, DEFAULT, "a", "a" * 40),
            Pr(2, "a", "b", "b" * 40),
            Pr(3, "b", "c", "c" * 40),
        ]
    )
    # (sha, descendant) pairs whose compare answers `ahead`.
    contains: set[tuple[str, str]] = field(
        default_factory=lambda: {("a" * 40, "b" * 40), ("a" * 40, "c" * 40), ("b" * 40, "c" * 40)}
    )
    # sha -> the deferral status's state on it.
    statuses: dict[str, str] = field(default_factory=dict)
    runs: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    broken: str = ""
    # A PR that closes the moment a pending deferral is written (a race with restack).
    closes_on_pending: int | None = None
    # The native gh stack, bottom first; None for a chain of bases never linked.
    linked: list[int] | None = field(default_factory=lambda: [1, 2, 3])
    # PRs carrying gitea-mq's `merge-queue` label.
    labelled: set[int] = field(default_factory=set)

    def pr(self, number: int) -> Pr:
        return next(p for p in self.prs if p.number == number)

    def serve(self, github: FakeGitHub) -> None:
        github.on("POST", r"/graphql$", responder=self._graphql)
        github.on("GET", r"/compare/", responder=self._compare)
        github.on("GET", r"/commits/[0-9a-f]+/status$", responder=self._status)
        github.on("POST", r"/statuses/", responder=self._post_status)
        github.on("GET", r"/actions/workflows/ci\.yml/runs$", responder=self._runs)
        github.on("POST", r"/rerun$", Reply(201, {}))
        github.on("POST", r"/force-cancel$", Reply(202, {}))
        github.on("GET", r"/actions/runs/\d+$", Reply(200, {"status": "completed"}))

    def _graphql(self, req: Request) -> Reply:
        if self.broken == "graphql":
            return Reply(502, {"message": "bad gateway"})
        assert isinstance(req.body, dict)
        variables = req.body["variables"]
        if "stackEntry" in str(req.body["query"]):
            return Reply(200, {"data": {"repository": {"pullRequest": self._stack_of(variables)}}})
        if "number" in variables:
            pr = self.pr(int(variables["number"]))
            node = {
                "number": pr.number,
                "isCrossRepository": pr.fork,
                "baseRefName": pr.base,
                "headRefName": pr.head,
                "headRefOid": pr.sha,
            }
            repo = {"defaultBranchRef": {"name": DEFAULT}, "pullRequest": node}
            return Reply(200, {"data": {"repository": repo}})
        live = [p for p in self.prs if p.is_open]
        parents: list[dict[str, object]] = [
            {"number": p.number, "isCrossRepository": p.fork, "isInMergeQueue": p.queued}
            for p in live
            if p.head == variables["base"]
        ]
        children: list[dict[str, object]] = [
            {"number": p.number, "isCrossRepository": p.fork, "headRefOid": p.sha}
            for p in live
            if p.base == variables["head"]
        ]
        repo = {"parents": page(parents), "children": page(children)}
        return Reply(200, {"data": {"repository": repo}})

    def _stack_of(self, variables: dict[str, object]) -> dict[str, object]:
        number = int(str(variables["number"]))
        if self.linked is None or number not in self.linked:
            return {"stackEntry": None, "stack": None}
        entries = [
            {
                "position": position,
                "pullRequest": {
                    "number": n,
                    "state": "OPEN" if self.pr(n).is_open else "MERGED",
                    "labels": {"nodes": [{"name": "merge-queue"}] if n in self.labelled else []},
                },
            }
            for position, n in enumerate(self.linked, start=1)
        ]
        return {
            "stackEntry": {"position": self.linked.index(number) + 1},
            "stack": {"entries": {"nodes": entries}},
        }

    def _compare(self, req: Request) -> Reply:
        if self.broken == "compare":
            return Reply(500, {"message": "boom"})
        sha, descendant = req.path.rsplit("/", 1)[1].split("...")
        return Reply(200, {"status": "ahead" if (sha, descendant) in self.contains else "diverged"})

    def _status(self, req: Request) -> Reply:
        sha = req.path.split("/")[-2]
        state = self.statuses.get(sha)
        found = [{"context": CONTEXT, "state": state}] if state else []
        return Reply(
            200, {"statuses": [{"context": "ci / node / biome", "state": "success"}, *found]}
        )

    def _post_status(self, req: Request) -> Reply:
        if self.broken == "post-status":
            return Reply(403, {"message": "Resource not accessible by integration"})
        assert isinstance(req.body, dict)
        self.statuses[req.path.rsplit("/", 1)[1]] = str(req.body["state"])
        if req.body["state"] == "pending" and self.closes_on_pending is not None:
            self.pr(self.closes_on_pending).is_open = False
        return Reply(201, {})

    def _runs(self, req: Request) -> Reply:
        return Reply(200, {"workflow_runs": self.runs.get(req.query["head_sha"], [])})


def page(nodes: list[dict[str, object]]) -> dict[str, object]:
    """Answer a connection the way GitHub does with first: 20."""
    return {"totalCount": len(nodes), "nodes": nodes[:20]}


def scope(github: FakeGitHub, stack: Stack, number: int, tmp_path: Path) -> dict[str, str]:
    stack.serve(github)
    output = tmp_path / "output"
    proc = run_runner(
        "stack-scope",
        env=github.env(
            PR_NUMBER=str(number), HEAD_SHA=stack.pr(number).sha, GITHUB_OUTPUT=str(output)
        ),
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return dict(line.split("=", 1) for line in output.read_text().splitlines())


def restack(
    github: FakeGitHub, stack: Stack, number: int, old_base: str = ""
) -> subprocess.CompletedProcess[str]:
    stack.serve(github)
    env = github.env(PR_NUMBER=str(number), CANCEL_WAIT_SECS="0", POLL_SECS="0", OLD_BASE=old_base)
    return run_runner("restack", "ci.yml", env=env)


def reruns(github: FakeGitHub) -> list[str]:
    return [r.path.split("/")[-2] for r in github.requests if r.path.endswith("/rerun")]


DEFERRED_B = {"b" * 40: "pending"}
B_RUN = {"b" * 40: [{"id": 22, "status": "completed"}]}


# --- stack-scope: who is deferred --------------------------------------------


def test_a_middle_pr_its_child_contains_is_deferred_with_a_pending_status_naming_the_child(
    github: FakeGitHub, tmp_path: Path
) -> None:
    stack = Stack()
    assert scope(github, stack, 2, tmp_path) == {"scope": "deferred", "stack_child": "3"}
    (posted,) = [r for r in github.requests if "/statuses/" in r.path]
    assert posted.path.endswith("b" * 40)
    assert isinstance(posted.body, dict)
    assert posted.body["state"] == "pending"
    assert posted.body["context"] == CONTEXT
    assert "stacked below #3" in str(posted.body["description"])


@pytest.mark.parametrize("number", [1, 3], ids=["bottom", "top"])
def test_the_bottom_and_the_top_run_full(github: FakeGitHub, tmp_path: Path, number: int) -> None:
    assert scope(github, Stack(), number, tmp_path)["scope"] == "full"
    assert not [r for r in github.requests if r.method == "POST" and "/statuses/" in r.path]


def test_the_bottom_runs_full_even_when_some_open_pr_has_master_as_its_head(
    github: FakeGitHub, tmp_path: Path
) -> None:
    # A same-repo PR from master into a release branch must not read as #1's parent.
    stack = Stack()
    stack.prs.append(Pr(9, "release", DEFAULT, "9" * 40))
    assert scope(github, stack, 1, tmp_path)["scope"] == "full"


def test_a_child_that_does_not_contain_this_head_does_not_defer_it(
    github: FakeGitHub, tmp_path: Path
) -> None:
    # #2 was pushed alone; #3 still holds #2's old head, so nothing covers the new one.
    stack = Stack(contains={("a" * 40, "b" * 40)})
    assert scope(github, stack, 2, tmp_path)["scope"] == "full"


def test_a_pr_whose_parent_is_queued_merges_next_and_runs_full(
    github: FakeGitHub, tmp_path: Path
) -> None:
    stack = Stack()
    stack.pr(1).queued = True
    assert scope(github, stack, 2, tmp_path)["scope"] == "full"


def test_a_pr_whose_base_branch_has_no_open_pr_merges_next_and_runs_full(
    github: FakeGitHub, tmp_path: Path
) -> None:
    # The parent merged and its branch stayed (the repo keeps merged branches).
    stack = Stack()
    stack.pr(1).is_open = False
    assert scope(github, stack, 2, tmp_path)["scope"] == "full"


def test_a_fork_pr_runs_full(github: FakeGitHub, tmp_path: Path) -> None:
    stack = Stack()
    stack.pr(2).fork = True
    assert scope(github, stack, 2, tmp_path)["scope"] == "full"


@pytest.mark.parametrize("broken", ["graphql", "compare", "post-status"])
def test_any_fact_it_cannot_read_or_write_means_a_full_run(
    github: FakeGitHub, tmp_path: Path, broken: str
) -> None:
    stack = Stack(broken=broken)
    assert scope(github, stack, 2, tmp_path)["scope"] == "full"


def test_a_child_closing_while_the_deferral_is_written_leaves_the_pr_full(
    github: FakeGitHub, tmp_path: Path
) -> None:
    # The close's restack read no pending status yet, so this run is the last chance.
    stack = Stack(closes_on_pending=3)
    assert scope(github, stack, 2, tmp_path)["scope"] == "full"
    assert stack.statuses["b" * 40] == "success"


def test_more_children_than_one_page_runs_full_and_restack_fails_loud(
    github: FakeGitHub, tmp_path: Path
) -> None:
    stack = Stack(statuses=dict(DEFERRED_B), runs=dict(B_RUN))
    stack.prs += [Pr(100 + i, "b", f"x{i}", f"{i:040x}") for i in range(20)]
    assert scope(github, stack, 2, tmp_path)["scope"] == "full"
    stack.statuses = dict(DEFERRED_B)
    proc = restack(github, stack, 1)
    assert proc.returncode == 1
    assert "::error::" in proc.stderr


def test_a_full_run_clears_the_deferral_an_earlier_run_left(
    github: FakeGitHub, tmp_path: Path
) -> None:
    stack = Stack(statuses={"b" * 40: "pending"})
    stack.pr(3).is_open = False
    assert scope(github, stack, 2, tmp_path)["scope"] == "full"
    assert stack.statuses["b" * 40] == "success"


# --- restack: every event that makes a deferred PR the top or next to merge ---


def test_closing_the_child_reruns_the_deferred_parent(github: FakeGitHub) -> None:
    # Also the child branch deleted: GitHub closes its PR.
    stack = Stack(statuses=dict(DEFERRED_B), runs=dict(B_RUN))
    stack.pr(3).is_open = False
    proc = restack(github, stack, 3)
    assert reruns(github) == ["22"], proc.stdout + proc.stderr


def test_retargeting_the_child_away_reruns_the_parent_it_left(github: FakeGitHub) -> None:
    stack = Stack(statuses=dict(DEFERRED_B), runs=dict(B_RUN))
    stack.pr(3).base = DEFAULT
    proc = restack(github, stack, 3, old_base="b")
    assert reruns(github) == ["22"], proc.stdout + proc.stderr


def test_a_child_push_that_drops_the_parent_reruns_it(github: FakeGitHub) -> None:
    stack = Stack(statuses=dict(DEFERRED_B), runs=dict(B_RUN))
    stack.contains.discard(("b" * 40, "c" * 40))
    proc = restack(github, stack, 3)
    assert reruns(github) == ["22"], proc.stdout + proc.stderr


@pytest.mark.parametrize("parent_event", ["merged", "merged-unlinked", "queued"])
def test_the_parent_merging_or_queueing_reruns_the_deferred_child(
    github: FakeGitHub, parent_event: str
) -> None:
    stack = Stack(statuses=dict(DEFERRED_B), runs=dict(B_RUN))
    if parent_event == "merged":
        # GitHub retargets a native stack's child to master as the parent merges
        # (#2188 -> #2193 at 17:54:25 on 2026-12-19), so no PR has a as its base.
        stack.pr(1).is_open = False
        stack.pr(2).base = DEFAULT
    elif parent_event == "merged-unlinked":
        # A chain of bases never linked with gh stack keeps its base branch.
        stack.linked = None
        stack.pr(1).is_open = False
    else:
        stack.pr(1).queued = True
    proc = restack(github, stack, 1)
    assert reruns(github) == ["22"], proc.stdout + proc.stderr


def test_a_still_covered_deferred_pr_is_left_alone(github: FakeGitHub) -> None:
    # #3 pushed again and still contains #2: #2 stays deferred.
    stack = Stack(statuses=dict(DEFERRED_B), runs=dict(B_RUN))
    proc = restack(github, stack, 3)
    assert reruns(github) == [], proc.stdout + proc.stderr
    assert "stays deferred" in proc.stdout


def test_a_closed_deferred_pr_in_the_stack_is_never_rerun(github: FakeGitHub) -> None:
    # #2 was abandoned while deferred; closing #3 must not spend a full run on it.
    stack = Stack(statuses=dict(DEFERRED_B), runs=dict(B_RUN))
    stack.pr(2).is_open = False
    stack.pr(3).is_open = False
    proc = restack(github, stack, 3)
    assert reruns(github) == [], proc.stdout + proc.stderr


def test_a_pr_that_was_never_deferred_is_never_rerun(github: FakeGitHub) -> None:
    # Every push to a top PR evaluates its parent; a full parent keeps its run.
    stack = Stack(runs=dict(B_RUN))
    stack.contains.discard(("b" * 40, "c" * 40))
    proc = restack(github, stack, 3)
    assert reruns(github) == [], proc.stdout + proc.stderr


def test_a_deferred_pr_with_no_run_to_rerun_fails_loud(github: FakeGitHub) -> None:
    stack = Stack(statuses=dict(DEFERRED_B))
    stack.pr(3).is_open = False
    proc = restack(github, stack, 3)
    assert proc.returncode == 1
    assert "::error::" in proc.stderr and "#2" in proc.stderr


def test_an_unreadable_stack_fails_loud_instead_of_leaving_the_pr_unnoticed(
    github: FakeGitHub,
) -> None:
    stack = Stack(statuses=dict(DEFERRED_B), runs=dict(B_RUN), broken="graphql")
    proc = restack(github, stack, 3)
    assert proc.returncode == 1
    assert "::error::" in proc.stderr


# --- gitea-mq: labelling the top queues the whole stack ----------------------


def four_deep() -> Stack:
    """Build master <- #1 (a) <- #2 (b) <- #3 (c) <- #4 (d)."""
    stack = Stack()
    stack.prs.append(Pr(4, "c", "d", "d" * 40))
    stack.contains |= {("a" * 40, "d" * 40), ("b" * 40, "d" * 40), ("c" * 40, "d" * 40)}
    stack.linked = [1, 2, 3, 4]
    return stack


def test_a_layer_of_a_stack_gitea_mq_queued_runs_full_ci(
    github: FakeGitHub, tmp_path: Path
) -> None:
    """Regression: with GitHub's queue off, a deferred layer of a gitea-mq-queued stack never got its gate."""
    stack = four_deep()
    stack.labelled = {4}
    assert scope(github, stack, 2, tmp_path)["scope"] == "full"


def test_without_the_label_the_middle_layer_stays_deferred(
    github: FakeGitHub, tmp_path: Path
) -> None:
    assert scope(github, four_deep(), 2, tmp_path)["scope"] == "deferred"


def test_labelling_the_top_reruns_every_deferred_layer_not_only_its_neighbour(
    github: FakeGitHub,
) -> None:
    stack = four_deep()
    stack.labelled = {4}
    stack.statuses = {"b" * 40: "pending", "c" * 40: "pending"}
    stack.runs = {
        "b" * 40: [{"id": 22, "status": "completed"}],
        "c" * 40: [{"id": 33, "status": "completed"}],
    }
    proc = restack(github, stack, 4)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(reruns(github)) == ["22", "33"]


def queued_under_an_unlinked_pr() -> Stack:
    """Build #2332's shape: a native stack #1 <- #2 <- #3, queued at its top, and #4 based on #3 but never linked."""
    stack = Stack()
    stack.prs.append(Pr(4, "c", "d", "d" * 40))
    stack.contains |= {("a" * 40, "d" * 40), ("b" * 40, "d" * 40), ("c" * 40, "d" * 40)}
    stack.labelled = {3}
    return stack


def test_labelling_a_deferred_pr_reruns_that_pr_itself(github: FakeGitHub) -> None:
    """Regression for #2332: restack re-ran every other layer and never the labelled PR."""
    stack = queued_under_an_unlinked_pr()
    stack.statuses = {"c" * 40: "pending"}
    stack.runs = {"c" * 40: [{"id": 33, "status": "completed"}]}
    proc = restack(github, stack, 3)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert reruns(github) == ["33"]
