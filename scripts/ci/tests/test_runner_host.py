"""runner.py's host-side subcommands: parallel and cancel-superseded.

Each runs the real script; the API half talks to the local fake GitHub.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import os
import subprocess

from github_fake import FakeGitHub, Reply, Request, run_runner
import pytest
import runner

SHA = "a" * 40
OTHER_SHA = "b" * 40


def plain_env(**extra: str) -> dict[str, str]:
    return {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), **extra}


# ── parallel ────────────────────────────────────────────────────────────────


def test_the_memory_guard_caps_pytest_workers() -> None:
    """A worker budget larger than the machine leaves exactly one worker, never zero."""
    proc = run_runner("parallel", "--env", env=plain_env(PYTEST_WORKER_GB="100000"))
    assert proc.returncode == 0, proc.stderr
    values = dict(line.split("=", 1) for line in proc.stdout.splitlines())
    assert values["PYTEST_XDIST_N"] == "1"
    assert values["PYTEST_XDIST"] == "1"
    assert "memory-capped" in proc.stderr


def test_the_memory_guard_caps_checks_run_at_once() -> None:
    """Regression: a 15-core laptop with 4 GB free ran six checks at once and swapped."""
    proc = run_runner("parallel", "--nx", env=plain_env(CHECK_GB="100000"))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "1"
    assert "memory-capped" in proc.stderr


VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     7544.
Pages inactive:                               286464.
Pages wired down:                             347572.
Pages purgeable:                                1000.
"Translation faults":                    25308918025.
File-backed pages:                            213389.
Anonymous pages:                              366562.
Pages stored in compressor:                  1119276.
Pages occupied by compressor:                 579074.
"""


def test_macos_used_memory_counts_wired_and_compressed_but_not_file_cache() -> None:
    assert runner.macos_used_bytes(VM_STAT) == (366562 - 1000 + 347572 + 579074) * 16384


# ── cancel-superseded ───────────────────────────────────────────────────────


def superseded(github: FakeGitHub, runs: list[dict[str, object]]) -> list[str]:
    github.on("GET", r"/actions/workflows/ci.yml/runs$", Reply(200, {"workflow_runs": runs}))
    github.on("POST", r"/runs/\d+/force-cancel$", Reply(202, {}))
    github.on(
        "POST", r"/runs/10/force-cancel$", Reply(409, {"message": "Cannot cancel a completed run"})
    )
    proc = run_runner(
        "cancel-superseded",
        env=github.env(
            GITHUB_RUN_ID="100",
            GITHUB_WORKFLOW_REF="theexperiencecompany/gaia/.github/workflows/ci.yml@refs/pull/9/merge",
            GITHUB_HEAD_REF="ci/example",
            GITHUB_EVENT_NAME="pull_request",
        ),
    )
    assert proc.returncode == 0, proc.stderr
    listing = next(r for r in github.requests if r.method == "GET")
    assert listing.query["branch"] == "ci/example"
    assert listing.query["event"] == "pull_request"
    return [r.path.split("/")[-2] for r in github.requests if r.method == "POST"]


def test_only_older_active_runs_are_cancelled(github: FakeGitHub) -> None:
    cancelled = superseded(
        github,
        [
            {"id": 90, "status": "in_progress"},
            {"id": 91, "status": "queued"},
            {"id": 92, "status": "completed"},
            {"id": 100, "status": "in_progress"},
            {"id": 101, "status": "queued"},
        ],
    )
    assert cancelled == ["90", "91"]


def test_a_gitea_mq_batch_run_cancels_the_runs_of_batch_branches_gitea_mq_deleted(
    github: FakeGitHub,
) -> None:
    """A bisected or landed batch's branch is deleted, but its push run keeps a runner busy."""
    # Every active push run of ci.yml; the later, narrower route answers this branch's own listing.
    github.on(
        "GET",
        r"/actions/workflows/ci.yml/runs$",
        Reply(
            200,
            {
                "workflow_runs": [
                    {"id": 90, "status": "in_progress", "head_branch": "gitea-mq/batch/7"},
                    {"id": 91, "status": "in_progress", "head_branch": "gitea-mq/batch/8"},
                    {"id": 92, "status": "in_progress", "head_branch": "feat/x"},
                    {"id": 100, "status": "in_progress", "head_branch": "gitea-mq/batch/9"},
                ]
            },
        ),
        query={"event": "push"},
    )
    github.on(
        "GET",
        r"/actions/workflows/ci.yml/runs$",
        Reply(200, {"workflow_runs": []}),
        query={"branch": "gitea-mq/batch/9"},
    )
    github.on(
        "GET",
        r"/git/matching-refs/heads/gitea-mq/$",
        Reply(
            200, [{"ref": "refs/heads/gitea-mq/batch/8"}, {"ref": "refs/heads/gitea-mq/batch/9"}]
        ),
    )
    github.on("POST", r"/runs/\d+/force-cancel$", Reply(202, {}))
    proc = run_runner(
        "cancel-superseded",
        env=github.env(
            GITHUB_RUN_ID="100",
            GITHUB_WORKFLOW_REF="theexperiencecompany/gaia/.github/workflows/ci.yml@refs/heads/gitea-mq/batch/9",
            GITHUB_REF_NAME="gitea-mq/batch/9",
            GITHUB_EVENT_NAME="push",
        ),
    )
    assert proc.returncode == 0, proc.stderr
    cancelled = [r.path.split("/")[-2] for r in github.requests if r.method == "POST"]
    assert cancelled == ["90"]


def test_a_superseded_master_run_is_force_cancelled_so_its_always_jobs_never_run(
    github: FakeGitHub,
) -> None:
    """Regression: a plain cancel still ran the old run's always() gate and deploy plan (run 40226045729)."""
    github.on(
        "GET",
        r"/actions/workflows/ci.yml/runs$",
        Reply(200, {"workflow_runs": [{"id": 90, "status": "in_progress"}]}),
    )
    github.on(
        "GET",
        r"/runs/90/jobs$",
        Reply(
            200,
            {
                "jobs": [
                    {"name": "lint-node", "status": "in_progress"},
                    # A deploy job that already finished (skipped or done) is not a deploy in flight.
                    {"name": "deploy-web / deploy-production", "status": "completed"},
                ]
            },
        ),
    )
    github.on("POST", r"/runs/\d+/force-cancel$", Reply(202, {}))
    proc = run_runner(
        "cancel-superseded",
        env=github.env(
            GITHUB_RUN_ID="100",
            GITHUB_WORKFLOW_REF="theexperiencecompany/gaia/.github/workflows/ci.yml@refs/heads/master",
            GITHUB_REF_NAME="master",
            GITHUB_EVENT_NAME="push",
        ),
    )
    assert proc.returncode == 0, proc.stderr
    posts = [r.path for r in github.requests if r.method == "POST"]
    assert posts == ["/repos/theexperiencecompany/gaia/actions/runs/90/force-cancel"]


@pytest.mark.parametrize(
    "job",
    [
        pytest.param({"name": "deploy-web / deploy-production", "status": "in_progress"}, id="web"),
        pytest.param(
            {"name": "trigger-build / trigger-deploy / deploy", "status": "in_progress"}, id="swarm"
        ),
        pytest.param(
            {"name": "deploy-usercontent-worker", "status": "in_progress"}, id="usercontent"
        ),
    ],
)
def test_a_superseded_master_run_mid_deploy_is_left_to_finish(
    github: FakeGitHub, job: dict[str, str]
) -> None:
    """A cancelled wrangler deploy leaves production's R2 cache half-filled; a cancelled stack deploy, a half-rolled Swarm."""
    github.on(
        "GET",
        r"/actions/workflows/ci.yml/runs$",
        Reply(200, {"workflow_runs": [{"id": 90, "status": "in_progress"}]}),
    )
    github.on("GET", r"/runs/90/jobs$", Reply(200, {"jobs": [job]}))
    github.on("POST", r"/runs/\d+/force-cancel$", Reply(202, {}))
    proc = run_runner(
        "cancel-superseded",
        env=github.env(
            GITHUB_RUN_ID="100",
            GITHUB_WORKFLOW_REF="theexperiencecompany/gaia/.github/workflows/ci.yml@refs/heads/master",
            GITHUB_REF_NAME="master",
            GITHUB_EVENT_NAME="push",
        ),
    )
    assert proc.returncode == 0, proc.stderr
    assert [r for r in github.requests if r.method == "POST"] == []


def test_a_run_that_cannot_be_cancelled_is_a_warning_not_a_failure(github: FakeGitHub) -> None:
    cancelled = superseded(
        github, [{"id": 10, "status": "in_progress"}, {"id": 11, "status": "queued"}]
    )
    assert cancelled == ["10", "11"]


# ── cancel-superseded on a merge group ──────────────────────────────────────

LIVE_SHA = "c" * 40
STALE_SHA = "d" * 40
QUEUE_REF = "gh-readonly-queue/master/pr-1505-" + LIVE_SHA


def queue_reply(*live: str, state: str = "AWAITING_CHECKS") -> Reply:
    nodes = [
        {"position": i, "state": state, "headCommit": {"oid": sha}}
        for i, sha in enumerate(live, start=1)
    ]
    entries = {"totalCount": len(nodes), "nodes": nodes}
    return Reply(200, {"data": {"repository": {"mergeQueue": {"entries": entries}}}})


def queue_cancel(
    github: FakeGitHub,
    runs: Sequence[Mapping[str, object]],
    queue: Reply,
) -> subprocess.CompletedProcess[str]:
    def listing(req: Request) -> Reply:
        matching = [r for r in runs if r["status"] == req.query.get("status")]
        return Reply(200, {"workflow_runs": matching})

    github.on("GET", r"/repos/[^/]+/[^/]+/actions/runs$", responder=listing)
    github.on("POST", r"/graphql$", queue)
    github.on("POST", r"/runs/\d+/force-cancel$", Reply(202, {}))
    github.on(
        "POST", r"/runs/10/force-cancel$", Reply(409, {"message": "Cannot cancel a completed run"})
    )
    github.on("POST", r"/runs/11/force-cancel$", Reply(403, {"message": "Resource not accessible"}))
    return run_runner(
        "cancel-superseded",
        env=github.env(
            GITHUB_RUN_ID="100",
            GITHUB_WORKFLOW_REF=f"theexperiencecompany/gaia/.github/workflows/ci.yml@refs/heads/{QUEUE_REF}",
            GITHUB_REF_NAME=QUEUE_REF,
            GITHUB_EVENT_NAME="merge_group",
            QUEUE_BASE_REF="refs/heads/master",
        ),
    )


def cancelled_runs(github: FakeGitHub) -> list[str]:
    return [r.path.split("/")[-2] for r in github.requests if r.path.endswith("/force-cancel")]


def test_a_merge_group_run_whose_entry_left_the_queue_is_cancelled(github: FakeGitHub) -> None:
    runs = [
        {"id": 90, "status": "in_progress", "head_sha": STALE_SHA},
        {"id": 91, "status": "queued", "head_sha": STALE_SHA},
    ]
    proc = queue_cancel(github, runs, queue_reply(LIVE_SHA))
    assert proc.returncode == 0, proc.stderr
    assert sorted(cancelled_runs(github)) == ["90", "91"]
    listings = [r for r in github.requests if r.path.endswith("/actions/runs")]
    assert {r.query["event"] for r in listings} == {"merge_group"}
    # Runs are read before the queue, so a group created in between is never in the listing.
    graphql = next(i for i, r in enumerate(github.requests) if r.path.endswith("/graphql"))
    assert graphql > github.requests.index(listings[-1])


def test_a_live_queue_entrys_run_is_kept(github: FakeGitHub) -> None:
    runs = [{"id": 90, "status": "queued", "head_sha": LIVE_SHA}]
    proc = queue_cancel(github, runs, queue_reply(STALE_SHA, LIVE_SHA))
    assert proc.returncode == 0, proc.stderr
    assert cancelled_runs(github) == []


def test_the_current_merge_group_run_is_never_cancelled(github: FakeGitHub) -> None:
    runs = [{"id": 100, "status": "in_progress", "head_sha": STALE_SHA}]
    proc = queue_cancel(github, runs, queue_reply(LIVE_SHA))
    assert proc.returncode == 0, proc.stderr
    assert cancelled_runs(github) == []


HEAD_SHA = "e" * 40
BUILT_RUNS: list[dict[str, object]] = [
    {"id": 90, "status": "in_progress", "head_sha": LIVE_SHA},
    {"id": 91, "status": "queued", "head_sha": STALE_SHA},
    {"id": 92, "status": "in_progress", "head_sha": HEAD_SHA},
]


def test_built_entries_behind_the_head_keep_their_runs(github: FakeGitHub) -> None:
    """Regression for the 2026-12-08 queue stall: each entry needs its own gate or it times out."""
    runs = [*BUILT_RUNS, {"id": 100, "status": "in_progress", "head_sha": LIVE_SHA}]
    proc = queue_cancel(github, runs, queue_reply(LIVE_SHA, STALE_SHA, HEAD_SHA))
    assert proc.returncode == 0, proc.stderr
    assert cancelled_runs(github) == []


def test_a_stale_run_that_finished_before_its_cancel_is_done(github: FakeGitHub) -> None:
    runs = [
        {"id": 10, "status": "in_progress", "head_sha": STALE_SHA},
        {"id": 12, "status": "queued", "head_sha": STALE_SHA},
    ]
    proc = queue_cancel(github, runs, queue_reply(LIVE_SHA))
    assert proc.returncode == 0, proc.stderr
    assert sorted(cancelled_runs(github)) == ["10", "12"]


def test_a_cancel_refused_for_any_other_reason_fails_the_step(github: FakeGitHub) -> None:
    runs = [{"id": 11, "status": "in_progress", "head_sha": STALE_SHA}]
    proc = queue_cancel(github, runs, queue_reply(LIVE_SHA))
    assert proc.returncode == 1
    assert "HTTP 403" in proc.stderr


@pytest.mark.parametrize(
    "queue",
    [
        # Partial data beside errors: an empty queue read this way would cancel every run.
        Reply(
            200,
            {
                "data": {"repository": {"mergeQueue": {"entries": {"totalCount": 0, "nodes": []}}}},
                "errors": [{"message": "Resource not accessible by integration"}],
            },
        ),
        Reply(502, {"message": "Bad gateway"}),
        Reply(200, {"data": {"repository": {"mergeQueue": None}}}),
        Reply(
            200,
            {"data": {"repository": {"mergeQueue": {"entries": {"totalCount": 2, "nodes": []}}}}},
        ),
    ],
)
def test_an_unreadable_queue_cancels_nothing_and_fails(github: FakeGitHub, queue: Reply) -> None:
    runs = [{"id": 90, "status": "in_progress", "head_sha": STALE_SHA}]
    proc = queue_cancel(github, runs, queue)
    assert proc.returncode == 1
    assert "::error::" in proc.stderr
    assert cancelled_runs(github) == []


@pytest.mark.parametrize("status", ["queued"])
def test_a_superseded_deploy_no_runner_picked_up_is_cancelled(
    github: FakeGitHub, status: str
) -> None:
    """A deploy still waiting for a runner wrote nothing; leaving it holds the deploy lock against HEAD."""
    github.on(
        "GET",
        r"/actions/workflows/ci.yml/runs$",
        Reply(200, {"workflow_runs": [{"id": 90, "status": "in_progress"}]}),
    )
    github.on(
        "GET",
        r"/runs/90/jobs$",
        Reply(200, {"jobs": [{"name": "deploy-web / deploy-production", "status": status}]}),
    )
    github.on("POST", r"/runs/\d+/force-cancel$", Reply(202, {}))
    proc = run_runner(
        "cancel-superseded",
        env=github.env(
            GITHUB_RUN_ID="100",
            GITHUB_WORKFLOW_REF="theexperiencecompany/gaia/.github/workflows/ci.yml@refs/heads/master",
            GITHUB_REF_NAME="master",
            GITHUB_EVENT_NAME="push",
        ),
    )
    assert proc.returncode == 0, proc.stderr
    posts = [r.path for r in github.requests if r.method == "POST"]
    assert posts == ["/repos/theexperiencecompany/gaia/actions/runs/90/force-cancel"]


# ── rescope ─────────────────────────────────────────────────────────────────

ALREADY_RUNNING = Reply(403, {"message": "This workflow is already running"})


def rescope(
    github: FakeGitHub, listed: str, cancels: Reply, reruns: list[Reply]
) -> subprocess.CompletedProcess[str]:
    """Run rescope against a head run that is completed by the time it is read on its own."""
    github.on(
        "GET",
        r"/actions/workflows/ci.yml/runs$",
        Reply(200, {"workflow_runs": [{"id": 90, "status": listed}]}),
    )
    github.on("GET", r"/actions/runs/90$", Reply(200, {"id": 90, "status": "completed"}))
    github.on("POST", r"/runs/90/force-cancel$", cancels)
    github.on("POST", r"/runs/90/rerun$", *reruns)
    return run_runner("rescope", "ci.yml", env=github.env(HEAD_SHA=SHA, POLL_SECS="0"))


def test_a_run_that_ends_before_its_cancel_is_still_rerun_on_the_new_base(
    github: FakeGitHub,
) -> None:
    ended = Reply(409, {"message": "Cannot cancel a workflow run that is completed."})
    proc = rescope(github, "in_progress", ended, [Reply(201, {})])
    assert proc.returncode == 0, proc.stderr
    assert github.posts() == ["force-cancel", "rerun"]


def test_a_run_another_retarget_already_rerun_is_restarted(github: FakeGitHub) -> None:
    """That re-run may have read the older base, so it is stopped and re-run again."""
    proc = rescope(github, "completed", Reply(202, {}), [ALREADY_RUNNING, Reply(201, {})])
    assert proc.returncode == 0, proc.stderr
    assert github.posts() == ["rerun", "force-cancel", "rerun"]


def test_a_rerun_refused_for_another_reason_fails(github: FakeGitHub) -> None:
    denied = Reply(403, {"message": "Resource not accessible by integration"})
    proc = rescope(github, "completed", Reply(202, {}), [denied])
    assert proc.returncode != 0
    assert "Resource not accessible" in proc.stdout + proc.stderr
    assert github.posts() == ["rerun"]
