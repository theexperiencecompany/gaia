"""`mise pr:ship` — gate, enqueue, follow the queue, watch the deploy (scripts/dev/pr_ship.py).

Agents hand-wrote "wait for quality-gate, enqueue, watch the deploy" loops that
crashed on transient gh errors. Every PR read and the enqueue mutation go through
the real lib/github.py client to scripts/ci/tests/github_fake.py's local server.
ci_remote's snapshot, watch and render, which test_ci_remote.py covers, are
replaced by canned reports, so these tests pin what pr:ship decides from them.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ci" / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ci_remote
from github_fake import FakeGitHub, Reply, Request, serve
import pr_ship

MERGE_SHA = "m" * 40
GROUP_SHA = "g" * 40
GROUP_BRANCH = f"gh-readonly-queue/master/pr-7-{GROUP_SHA}"


def pr_node(
    *,
    state: str = "OPEN",
    in_queue: bool = False,
    unresolved: int = 0,
    stacked: bool = False,
    removal: str | None = None,
) -> dict[str, Any]:
    merged = state == "MERGED"
    return {
        "id": "PR_node7",
        "number": 7,
        "state": state,
        "isDraft": False,
        "headRefName": "feat/thing",
        "baseRefName": "master",
        "isInMergeQueue": in_queue,
        "mergedAt": "2026-12-06T10:00:00Z" if merged else None,
        "mergeCommit": {"oid": MERGE_SHA} if merged else None,
        "stack": {"number": 3} if stacked else None,
        "reviewThreads": {
            "totalCount": unresolved + 1,
            "nodes": [{"isResolved": True}] + [{"isResolved": False}] * unresolved,
        },
        "timelineItems": {
            "nodes": [{"id": f"RFMQ_{removal}", "reason": removal}] if removal else []
        },
    }


class Queue:
    """Serves PR #7's reads in order (the last repeats) and records every enqueue.

    A Reply among the states is served as is: an outage in place of one read.
    """

    def __init__(self, *states: dict[str, Any] | Reply) -> None:
        self.states = list(states)
        self.enqueued: list[Any] = []
        self.runs: list[dict[str, Any]] = []

    def respond(self, req: Request) -> Reply:
        if req.path.endswith("/actions/runs"):
            return Reply(body={"workflow_runs": self.runs})
        body = req.body if isinstance(req.body, dict) else {}
        if "enqueuePullRequest" in body.get("query", ""):
            self.enqueued.append(body["variables"]["id"])
            entry = {"position": 1, "state": "QUEUED"}
            return Reply(body={"data": {"enqueuePullRequest": {"mergeQueueEntry": entry}}})
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        if isinstance(state, Reply):
            return state
        return Reply(body={"data": {"repository": {"pullRequest": state}}})


HEAD_SHA = "e" * 40
GATE_PENDING = {
    "pr": {"mergeable": "MERGEABLE"},
    "head": {"sha": HEAD_SHA},
    "gate_runs": 1,
    "blocking_red": [],
    "checks": [],
}
GATE_NO_RUN = {**GATE_PENDING, "gate_runs": 0}
GATE_GREEN = {
    "pr": {"mergeable": "MERGEABLE"},
    "head": {"sha": HEAD_SHA},
    "gate_runs": 1,
    "blocking_red": [],
    "checks": [{"name": "quality-gate", "status": "passed"}],
}
GATE_RED = {
    "pr": {"mergeable": "MERGEABLE"},
    "head": {"sha": HEAD_SHA},
    "gate_runs": 1,
    "blocking_red": ["lint-python"],
    "checks": [{"name": "lint-python", "status": "failed"}],
}


class Ci:
    """Stands in for ci_remote's snapshot / watch / render and records what pr:ship asked of them."""

    def __init__(self, gate: list[dict[str, Any]], deploy_exit: int = 0) -> None:
        self.gate = gate
        self.deploy_exit = deploy_exit
        self.snapshots: list[ci_remote.Target] = []
        self.watched: list[ci_remote.Target] = []
        self.rendered: list[dict[str, Any]] = []

    def snapshot_once(self, _repo: object, target: ci_remote.Target, with_stack: bool):
        self.snapshots.append(target)
        if target.pr_number is None:
            return {"merge_group": target.sha}, 1
        return (self.gate.pop(0) if len(self.gate) > 1 else self.gate[0]), 0

    def watch(self, _repo: object, target: ci_remote.Target, options: ci_remote.Options):
        assert options.watch and options.fail_fast, "the deploy is watched as ci:watch does"
        self.watched.append(target)
        return {"deploy": target.sha}, self.deploy_exit

    def render(self, report: dict[str, Any], verbose: bool) -> None:
        self.rendered.append(report)


class Clock:
    """pr:ship's clock: a sleep moves it on at once, so a wait that never ends runs out of budget."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGitHub]:
    with serve() as fake_api:
        fake_api.point_client(monkeypatch)
        yield fake_api


@pytest.fixture
def ship(api: FakeGitHub, monkeypatch: pytest.MonkeyPatch):
    """Wire a Queue and a Ci, then run `pr:ship 7`; returns its exit code."""
    gh_calls: list[list[str]] = []

    def run(queue: Queue, ci: Ci) -> tuple[int, list[list[str]]]:
        for method in ("GET", "POST"):
            api.on(method, ".*", responder=queue.respond)
        monkeypatch.setattr(pr_ship, "parse_repo", lambda: ("o", "r"))
        monkeypatch.setattr(pr_ship, "time", Clock())
        monkeypatch.setattr(ci_remote, "snapshot_once", ci.snapshot_once)
        monkeypatch.setattr(ci_remote, "watch", ci.watch)
        monkeypatch.setattr(ci_remote, "render", ci.render)
        monkeypatch.setattr(ci_remote, "compact_report", lambda r: {"failed": r["blocking_red"]})

        def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
            gh_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(pr_ship.subprocess, "run", fake_run)
        return pr_ship.main(["7"]), gh_calls

    return run


def test_a_green_pr_is_enqueued_followed_to_its_merge_and_its_deploy_watched(ship) -> None:
    queue = Queue(
        pr_node(),
        pr_node(),
        pr_node(),
        pr_node(in_queue=True),
        pr_node(state="MERGED"),
    )
    ci = Ci([GATE_PENDING, GATE_GREEN])
    code, gh_calls = ship(queue, ci)
    assert code == 0
    assert queue.enqueued == ["PR_node7"]
    assert gh_calls == []
    assert len(ci.snapshots) == 2, "enqueued before quality-gate passed"
    assert ci.watched == [ci_remote.Target("master", None, sha=MERGE_SHA)]


def test_a_failed_deploy_fails_the_ship(ship) -> None:
    queue = Queue(pr_node(), pr_node(), pr_node(), pr_node(state="MERGED"))
    code, _ = ship(queue, Ci([GATE_GREEN], deploy_exit=1))
    assert code == 1


def test_a_stacked_pr_is_enqueued_through_gh_stack_merge(ship) -> None:
    node = pr_node(stacked=True)
    queue = Queue(node, node, node, pr_node(stacked=True, state="MERGED"))
    code, gh_calls = ship(queue, Ci([GATE_GREEN]))
    assert code == 0
    assert gh_calls == [["gh", "stack", "merge", "7", "--yes"]]
    assert queue.enqueued == []


def test_an_unresolved_thread_stops_before_any_wait_or_enqueue(
    ship, capsys: pytest.CaptureFixture[str]
) -> None:
    queue = Queue(pr_node(unresolved=2))
    ci = Ci([GATE_GREEN])
    code, _ = ship(queue, ci)
    assert code == 1
    assert "#7 has 2 unresolved review threads" in capsys.readouterr().err
    assert ci.snapshots == []
    assert queue.enqueued == []


def test_a_red_gate_prints_the_status_report_and_never_enqueues(
    ship, capsys: pytest.CaptureFixture[str]
) -> None:
    queue = Queue(pr_node())
    code, _ = ship(queue, Ci([GATE_PENDING, GATE_RED]))
    assert code == 1
    captured = capsys.readouterr()
    assert '"lint-python"' in captured.out
    assert "#7 cannot pass its gate" in captured.err
    assert queue.enqueued == []


def test_a_head_no_ci_run_exists_for_fails_fast_instead_of_waiting_out_the_budget(
    ship, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression for #2144: a push GitHub dropped left pr:ship waiting an hour on a gate never created."""
    queue = Queue(pr_node())
    code, _ = ship(queue, Ci([GATE_NO_RUN]))
    assert code == 1
    assert (
        f"no CI run exists for {HEAD_SHA}: close and reopen the PR or push"
        in capsys.readouterr().err
    )
    assert queue.enqueued == []


def test_a_ci_run_that_appears_within_the_grace_of_a_fresh_push_is_waited_for(ship) -> None:
    queue = Queue(pr_node(), pr_node(), pr_node(), pr_node(in_queue=True), pr_node(state="MERGED"))
    code, _ = ship(queue, Ci([GATE_NO_RUN, GATE_PENDING, GATE_GREEN]))
    assert code == 0


def test_an_ejection_prints_the_reason_and_the_merge_groups_lanes(
    ship, capsys: pytest.CaptureFixture[str]
) -> None:
    queue = Queue(
        pr_node(),
        pr_node(),
        pr_node(),
        pr_node(in_queue=True),
        pr_node(removal="FAILED_CHECKS"),
    )
    queue.runs = [
        {"id": 5, "head_branch": "gh-readonly-queue/master/pr-70-x", "head_sha": "x"},
        {"id": 9, "head_branch": GROUP_BRANCH, "head_sha": GROUP_SHA},
    ]
    ci = Ci([GATE_GREEN])
    code, _ = ship(queue, ci)
    assert code == 1
    assert "#7 left the merge queue: FAILED_CHECKS" in capsys.readouterr().out
    assert ci.snapshots[-1] == ci_remote.Target(GROUP_BRANCH, None, sha=GROUP_SHA)
    assert ci.rendered == [{"merge_group": GROUP_SHA}]
    assert ci.watched == []


def test_an_earlier_ejection_is_not_mistaken_for_this_one(ship) -> None:
    """Right after the enqueue GitHub may not list the PR in the queue yet; an old removal is not news."""
    old = pr_node(removal="FAILED_CHECKS")
    queue = Queue(old, old, old, old, pr_node(state="MERGED"))
    code, _ = ship(queue, Ci([GATE_GREEN]))
    assert code == 0


def test_the_removal_the_queue_records_on_merge_is_not_an_ejection(ship) -> None:
    queue = Queue(
        pr_node(), pr_node(), pr_node(), pr_node(removal="merged"), pr_node(state="MERGED")
    )
    code, _ = ship(queue, Ci([GATE_GREEN]))
    assert code == 0


def test_an_outage_past_the_clients_retries_skips_one_poll(
    ship, capsys: pytest.CaptureFixture[str]
) -> None:
    # The fourth read is the first queue poll; all three of the client's attempts see a 502.
    outage = [Reply(502, {"message": "Bad gateway"})] * 3
    queue = Queue(pr_node(), pr_node(), pr_node(), *outage, pr_node(state="MERGED"))
    code, _ = ship(queue, Ci([GATE_GREEN]))
    err = capsys.readouterr().err
    assert code == 0, err
    assert "poll skipped" in err
