#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# ///
"""runner.py — everything about WHERE and HOW HARD a CI job runs.

Subcommands:
  cancel-superseded   Force-cancel older queued/in-progress runs of this workflow
                      on this branch (per-SHA concurrency needs it); on a
                      merge group, every active merge_group run whose head is
                      no longer a live merge-queue entry; on a gitea-mq branch,
                      every run whose batch branch is gone.
  rescope <workflow>  Re-run the PR head's latest pull_request run of
                      <workflow> in full, force-cancelling it first if it is
                      still going: a retarget (pr-title.yml) re-scopes CI
                      without a run of its own on `edited`.
  parallel [flag]     Emit parallelism sized from this runner's CPU/RAM.
                      Flags: --nx --pytest --pytest-n --ruff --docker
                      --env (default) --json.
  run-job JOB         Run JOB's checks detect selected (nx tasks whose target's
                      metadata.ci.job is JOB, minus the reused) through nx,
                      and write each task's result for `verdict.py post-statuses`.

Env contract:
  every API call      lib/github.py's (token, base URL, timeout, retries).
  cancel-superseded   GITHUB_REPOSITORY, GITHUB_RUN_ID, GITHUB_WORKFLOW_REF,
                      GITHUB_HEAD_REF or GITHUB_REF_NAME, GITHUB_EVENT_NAME,
                      QUEUE_BASE_REF (merge_group: the queue's branch).
  rescope             GITHUB_REPOSITORY, HEAD_SHA (the PR head), CANCEL_WAIT_SECS
                      (180), POLL_SECS (10).
  parallel            PYTEST_WORKER_GB (1.5) — per-xdist-worker RAM budget.
                      CHECK_GB (2) — RAM budget per check run at once.
  run-job             JOB_TASKS (detect's job_tasks), REUSED (detect's reused),
                      RESULTS_FILE (where the task results land; required).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import cast
import urllib.parse

from lib import nx_affected
from lib.github import (
    GitHub,
    GitHubError,
    Json,
    field_of,
    records,
    text_of,
)

HERE = Path(__file__).resolve().parent

# The GitHub-hosted Linux image, by release: ubuntu-latest moves under us (it
# rolled to 26.04 job by job, run 45079269367). check_tool_pins.py holds every
# literal runs-on in .github to this release.
HOSTED_LINUX_IMAGE = "ubuntu-24.04"

ACTIVE_RUN_STATUSES = frozenset({"queued", "pending", "waiting", "in_progress"})
WORKFLOW_FILE = re.compile(r".*/\.github/workflows/([^@]+)@.*")


class Die(Exception):
    """A fail-loud stop: printed as one ::error:: line, exit 1."""


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def ok(message: str) -> None:
    print(message, flush=True)


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name) or str(default)
    try:
        return int(raw)
    except ValueError as err:
        raise Die(f"{name}={raw!r} is not an integer") from err


def env_required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise Die(f"{name} is required")
    return value


def workflow_file() -> str:
    ref = env_required("GITHUB_WORKFLOW_REF")
    match = WORKFLOW_FILE.fullmatch(ref)
    if match is None:
        raise Die(f"GITHUB_WORKFLOW_REF {ref!r} names no .github/workflows file")
    return cast("str", match.group(1))


def head_branch() -> str:
    return os.environ.get("GITHUB_HEAD_REF") or env_required("GITHUB_REF_NAME")


# ── cancel-superseded ─────────────────────────────────────────────────────

# Not concurrency.cancel-in-progress: a shared group makes the new run wait out
# the old one's cancel. Per-SHA groups plus this async cancel.
# A merge group's ref is new on every queue rebuild, so no branch or
# concurrency group links a stale group's runs to the live one: the queue does.
# Always force-cancel: a plain cancel still runs the old run's always() gate and
# deploy plan, whose build.yml call took the one pending slot of build.yml's
# group from the newest run's build phase (run 40226045729), and a gate that
# concludes failure drops a merge group from the queue (run 40057428378).

MERGE_QUEUE_QUERY = """
query($owner: String!, $name: String!, $branch: String!) {
  repository(owner: $owner, name: $name) {
    mergeQueue(branch: $branch) {
      entries(first: 100) { totalCount nodes { position state headCommit { oid } } }
    }
  }
}
"""
# GitHub's answer when the run completed between the listing and the cancel.
CANCEL_ALREADY_COMPLETED = 409


def _cancel(gh: GitHub, repo: str, run_id: int, why: str) -> None:
    try:
        gh.post(f"repos/{repo}/actions/runs/{run_id}/force-cancel")
    except GitHubError as err:
        if err.status != CANCEL_ALREADY_COMPLETED:
            raise
        ok(f"run {run_id} completed before its cancel landed")
        return
    ok(f"cancelled {why} run {run_id}")


# A production deploy is never cancelled mid-flight: a cancelled wrangler deploy
# leaves R2's prerendered cache half-filled, a cancelled stack deploy a half-rolled
# Swarm. Only a deploy job a runner has picked up can be writing; one still
# queued for a runner or a concurrency lock has touched nothing, and leaving it
# made the newer run wait behind a deploy that would only skip as superseded
# (an 18 min hosted-runner wait on 2026-12-02). The newer run deploys after a
# running one, queued behind the deploy jobs' own concurrency groups.
DEPLOY_JOB_PREFIXES = ("deploy-web", "trigger-build", "deploy-usercontent-worker")


def _deploying(gh: GitHub, repo: str, run_id: int) -> bool:
    jobs = gh.collect(f"repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100", "jobs")
    return any(
        field_of(job, "name", str).startswith(DEPLOY_JOB_PREFIXES)
        and field_of(job, "status", str) == "in_progress"
        for job in jobs
    )


def _cancel_superseded_branch_runs(gh: GitHub, repo: str, run_id: int) -> None:
    workflow, branch = workflow_file(), head_branch()
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    # Query only active statuses instead of paginating every historical run on the branch.
    runs = [
        run
        for status in sorted(ACTIVE_RUN_STATUSES)
        for run in gh.collect(
            f"repos/{repo}/actions/workflows/{workflow}/runs?"
            + urllib.parse.urlencode(
                {"branch": branch, "event": event, "status": status, "per_page": 100}
            ),
            "workflow_runs",
        )
    ]
    older = sorted(
        {
            field_of(r, "id", int)
            for r in runs
            if field_of(r, "id", int) < run_id and field_of(r, "status", str) in ACTIVE_RUN_STATUSES
        }
    )
    if not older:
        ok(f"no superseded {workflow} runs on {branch}")
    for old in older:
        if event == "push" and _deploying(gh, repo, old):
            ok(f"run {old} is deploying to production: left to finish, this run deploys after it")
            continue
        _cancel(gh, repo, old, "superseded")


def _queue_entries(gh: GitHub, repo: str, branch: str) -> list[Json]:
    owner, name = repo.split("/", 1)
    data = gh.graphql(MERGE_QUEUE_QUERY, {"owner": owner, "name": name, "branch": branch})
    queue = field_of(field_of(data, "repository", dict), "mergeQueue", dict)
    entries = field_of(queue, "entries", dict)
    nodes = records(entries, "nodes")
    if field_of(entries, "totalCount", int) != len(nodes):
        raise GitHubError(f"the {branch} merge queue holds more entries than one page reads")
    return nodes


def _entry_head(entry: Json) -> str | None:
    head = entry.get("headCommit")
    return field_of(cast("Json", head), "oid", str) if isinstance(head, dict) else None


def _cancel_dead_merge_groups(gh: GitHub, repo: str, run_id: int) -> None:
    branch = env_required("QUEUE_BASE_REF").removeprefix("refs/heads/")
    # Runs before the queue: a group created in between is then missing from the
    # listing, instead of listed yet absent from an older queue snapshot.
    runs = [
        run
        for status in sorted(ACTIVE_RUN_STATUSES)
        for run in gh.collect(
            f"repos/{repo}/actions/runs?event=merge_group&status={status}&per_page=100",
            "workflow_runs",
        )
    ]
    entries = _queue_entries(gh, repo, branch)
    live = {head for entry in entries if (head := _entry_head(entry))}
    dead = [
        other
        for run in runs
        if (other := field_of(run, "id", int)) != run_id
        and field_of(run, "head_sha", str) not in live
    ]
    if not dead:
        ok(f"every active merge_group run is needed by one of {len(live)} live queue entries")
    for stale in dead:
        _cancel(gh, repo, stale, "dead merge-group")


# gitea-mq's batch and merge branches. It deletes one once the batch landed or
# was bisected away, but GitHub keeps the push run on it going.
QUEUE_BRANCH_PREFIX = "gitea-mq/"


def _cancel_dead_queue_branch_runs(gh: GitHub, repo: str, run_id: int) -> None:
    workflow = workflow_file()
    runs = {
        field_of(run, "id", int): run
        for status in sorted(ACTIVE_RUN_STATUSES)
        for run in gh.collect(
            f"repos/{repo}/actions/workflows/{workflow}/runs?event=push&status={status}&per_page=100",
            "workflow_runs",
        )
    }
    refs = gh.get_list(f"repos/{repo}/git/matching-refs/heads/{QUEUE_BRANCH_PREFIX}")
    live = {text_of(ref, "ref").removeprefix("refs/heads/") for ref in refs}
    dead = [
        other
        for other, run in runs.items()
        if other != run_id
        and (branch := field_of(run, "head_branch", str)).startswith(QUEUE_BRANCH_PREFIX)
        and branch not in live
    ]
    if not dead:
        ok(f"every active {workflow} run on a {QUEUE_BRANCH_PREFIX} branch still has its branch")
    for stale in dead:
        _cancel(gh, repo, stale, "deleted gitea-mq branch")


def cmd_cancel_superseded(_args: list[str]) -> int:
    repo = env_required("GITHUB_REPOSITORY")
    run_id = env_int("GITHUB_RUN_ID", 0)
    gh = GitHub.from_env()
    if os.environ.get("GITHUB_EVENT_NAME") == "merge_group":
        _cancel_dead_merge_groups(gh, repo, run_id)
        return 0
    _cancel_superseded_branch_runs(gh, repo, run_id)
    if head_branch().startswith(QUEUE_BRANCH_PREFIX):
        _cancel_dead_queue_branch_runs(gh, repo, run_id)
    return 0


# ── rescope ───────────────────────────────────────────────────────────────

# ci.yml does not run on `edited`: that run created every job's check row and
# replaced the commit's real ones with "Skipped". A re-run keeps the original
# payload, which is fine: detect resolves the base from the API
# (`changes.sh base`), and a re-run attempt reuses no earlier pass. GitHub
# re-runs a run only once it completed (403 "already running"), so a run still
# going is force-cancelled first.


def _wait_completed(gh: GitHub, run: str, wait: int, poll: int) -> bool:
    deadline = time.monotonic() + wait
    while (status := field_of(gh.get(run), "status", str)) != "completed":
        if time.monotonic() >= deadline:
            log(f"rescope: {run} still {status} after {wait}s")
            return False
        time.sleep(poll)
    return True


# GitHub's answer to re-running a run that is going, as when two retargets re-run it at once.
# A missing permission is a 403 too, so the message tells them apart.
RERUN_ALREADY_RUNNING = "already running"


def _rerun(gh: GitHub, run: str) -> bool:
    """Re-run a completed run; False when it is going again already."""
    try:
        gh.post(f"{run}/rerun")
    except GitHubError as err:
        if RERUN_ALREADY_RUNNING not in str(err):
            raise
        return False
    return True


def _requeue(gh: GitHub, repo: str, run_id: int, wait: int, poll: int) -> bool:
    """Stop run_id and re-run it; False when it does not stop in time."""
    run = f"repos/{repo}/actions/runs/{run_id}"
    while True:
        _cancel(gh, repo, run_id, "rescoped")
        if not _wait_completed(gh, run, wait, poll):
            return False
        if _rerun(gh, run):
            return True


def _rerun_head_run(gh: GitHub, repo: str, workflow: str, sha: str) -> int | None:
    """Re-run sha's latest pull_request run of workflow in full; None when it has no run yet."""
    query = urllib.parse.urlencode({"head_sha": sha, "event": "pull_request", "per_page": 1})
    runs = records(
        gh.get(f"repos/{repo}/actions/workflows/{workflow}/runs?{query}"), "workflow_runs"
    )
    if not runs:
        return None
    run_id = field_of(runs[0], "id", int)
    run = f"repos/{repo}/actions/runs/{run_id}"
    done = field_of(runs[0], "status", str) == "completed" and _rerun(gh, run)
    if not done and not _requeue(
        gh, repo, run_id, env_int("CANCEL_WAIT_SECS", 180), env_int("POLL_SECS", 10)
    ):
        raise Die(
            f"run {run_id} on {sha} was force-cancelled but has not completed — "
            "re-run it in full by hand once it does, or push, so CI checks it again"
        )
    return run_id


def cmd_rescope(args: list[str]) -> int:
    if len(args) != 1:
        raise Die("usage: runner.py rescope <workflow file>")
    repo, sha = env_required("GITHUB_REPOSITORY"), env_required("HEAD_SHA")
    run_id = _rerun_head_run(GitHub.from_env(), repo, args[0], sha)
    if run_id is None:
        ok(f"rescope: no {args[0]} run on {sha} yet — the one its push starts reads the new base")
    else:
        ok(f"rescope: run {run_id} re-run in full against the PR's new base")
    return 0


# ── parallel ──────────────────────────────────────────────────────────────

GIB_KB = 1024 * 1024
PER_WORKER_GB_DEFAULT = "1.5"  # measured peak 1.04-1.05 GB/worker
CHECK_GB_DEFAULT = "2"  # measured peaks: ty 1.5, biome 1.6, jscpd 1.4, tsrs 0.8
HEADROOM_GB = 4  # OS, docker, the runner agent, the coordinating pytest process
MIN_CPU_WORKERS = 4
BIG_HOST_THREADS = 14
MID_HOST_THREADS = 7
LOW_MEM_BIG_HOST_GB = 12
BIG_HOST_NX = 6  # benchmark run 33108678517: --parallel 4 42s, 8 59s; 6 leaves room for a lane
LOW_MEM_BIG_HOST_NX = 8
SMALL_HOST_NX = 4
SMALL_HOST_DOCKER = 2


def _nproc() -> int:
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 2


def macos_used_bytes(vm_stat: str) -> int:
    """Return what Activity Monitor calls Memory Used: app, wired and compressed, not the file cache."""
    page = re.search(r"page size of (\d+) bytes", vm_stat)
    if page is None:
        raise Die(f"vm_stat printed no page size: {vm_stat[:200]}")
    pages = {name: int(n) for name, n in re.findall(r"^([^:\n]+):\s+(\d+)\.$", vm_stat, re.M)}
    used = (
        pages["Anonymous pages"]
        - pages["Pages purgeable"]
        + pages["Pages wired down"]
        + pages["Pages occupied by compressor"]
    )
    return used * int(page.group(1))


def _memory_gb() -> tuple[int, int]:
    """Total and currently-available GiB: available, because several runners share the box."""
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        fields = dict(
            line.split(":", 1) for line in meminfo.read_text().splitlines() if ":" in line
        )
        total = int(fields["MemTotal"].split()[0]) // GIB_KB
        return total, int(fields["MemAvailable"].split()[0]) // GIB_KB
    total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    vm_stat = subprocess.run(["vm_stat"], capture_output=True, text=True, check=True).stdout
    return total // 1024**3, max(total - macos_used_bytes(vm_stat), 0) // 1024**3


def _running_xdist_workers() -> int:
    proc = Path("/proc")
    if not proc.is_dir():
        return 0
    count = 0
    for cmdline in proc.glob("[0-9]*/cmdline"):
        try:
            args = cmdline.read_bytes().replace(b"\0", b" ")
        except OSError:
            continue  # the process exited between the listing and the read
        if b"[pytest-xdist" in args and cmdline.parent.name != str(os.getpid()):
            count += 1
    return count


@dataclass(frozen=True)
class Parallelism:
    nproc: int
    mem_gb: int
    mem_avail_gb: int
    nx: int
    pytest_n: int
    pytest_capped: bool
    docker: int

    @property
    def pytest(self) -> str:
        return str(self.pytest_n) if self.pytest_capped else "auto"

    def env(self) -> str:
        pairs = {
            "NX_PARALLEL": self.nx,
            "PYTEST_XDIST": self.pytest,
            "PYTEST_XDIST_N": self.pytest_n,
            "RUFF_JOBS": self.nproc,
            "DOCKER_JOBS": self.docker,
            "NPROC": self.nproc,
            "MEM_GB": self.mem_gb,
            "MEM_AVAIL_GB": self.mem_avail_gb,
        }
        return "\n".join(f"{k}={v}" for k, v in pairs.items())

    def as_json(self) -> str:
        doc = {
            "nproc": self.nproc,
            "mem_gb": self.mem_gb,
            "nx_parallel": self.nx,
            "pytest_xdist": self.pytest,
            "pytest_xdist_n": self.pytest_n,
            "ruff_jobs": self.nproc,
            "docker_jobs": self.docker,
        }
        return json.dumps(doc, separators=(",", ":"))


def measure_parallelism() -> Parallelism:
    nproc = _nproc()
    mem_gb, mem_avail_gb = _memory_gb()
    if nproc >= BIG_HOST_THREADS:
        nx = LOW_MEM_BIG_HOST_NX if mem_gb < LOW_MEM_BIG_HOST_GB else BIG_HOST_NX
        pytest_n, docker = 16, nproc
    elif nproc >= MID_HOST_THREADS:
        nx, pytest_n, docker = nproc, nproc, nproc
    else:
        nx, pytest_n, docker = SMALL_HOST_NX, nproc, SMALL_HOST_DOCKER
    per_check = float(os.environ.get("CHECK_GB") or CHECK_GB_DEFAULT)
    mem_checks = max(int(mem_avail_gb / per_check), 1)
    if mem_checks < nx:
        log(
            f"detect-parallel: memory-capped checks {nx} -> {mem_checks} "
            f"({mem_avail_gb}G available, {per_check:g}G/check)"
        )
        nx = mem_checks
    capped = False
    # Lanes landing together share the cores instead of fighting for them.
    running = _running_xdist_workers()
    cpu_workers = max(nproc - running, MIN_CPU_WORKERS)
    if cpu_workers < pytest_n:
        log(
            f"detect-parallel: cpu-capped pytest workers {pytest_n} -> {cpu_workers} "
            f"({running} xdist workers already running on this host)"
        )
        pytest_n, capped = cpu_workers, True
    per_worker = float(os.environ.get("PYTEST_WORKER_GB") or PER_WORKER_GB_DEFAULT)
    mem_workers = max(int((mem_avail_gb - HEADROOM_GB) / per_worker), 1)
    if mem_workers < pytest_n:
        log(
            f"detect-parallel: memory-capped pytest workers {pytest_n} -> {mem_workers} "
            f"({mem_avail_gb}G available, {per_worker:g}G/worker)"
        )
        pytest_n, capped = mem_workers, True
    return Parallelism(nproc, mem_gb, mem_avail_gb, nx, pytest_n, capped, docker)


def cmd_parallel(args: list[str]) -> int:
    flag = args[0] if args else "--env"
    views: dict[str, Callable[[Parallelism], object]] = {
        "--nx": lambda p: p.nx,
        "--pytest": lambda p: p.pytest,
        "--pytest-n": lambda p: p.pytest_n,
        "--ruff": lambda p: p.nproc,
        "--docker": lambda p: p.docker,
        "--env": Parallelism.env,
        "--json": Parallelism.as_json,
    }
    if flag not in views:
        log(f"unknown arg {flag}")
        return 1
    print(views[flag](measure_parallelism()))
    return 0


# ── run-job ───────────────────────────────────────────────────────────────
# A grouped job's checks are nx tasks (nx_affected.run). A failed check's status
# is posted the moment its last task finishes, so a red check shows while the slow
# ones still run; post-statuses at the job's end posts the rest, the job's record
# and the verdict.


def cmd_run_job(args: list[str]) -> int:
    if len(args) != 1:
        raise Die("usage: runner.py run-job <job>")
    job = args[0]
    planned = cast("list[str]", json.loads(os.environ.get("JOB_TASKS") or "{}").get(job, []))
    reused = cast("dict[str, str]", json.loads(os.environ.get("REUSED") or "{}"))
    results_file = Path(env_required("RESULTS_FILE"))
    known = nx_affected.checks()
    tasks = [
        task for task in planned if known[task].runner == "nx" and known[task].check not in reused
    ]
    waiting: dict[str, set[str]] = {}
    for task in tasks:
        waiting.setdefault(str(known[task].check), set()).add(task)
    results: dict[str, nx_affected.TaskResult] = {}

    def on_done(task: str, result: nx_affected.TaskResult) -> None:
        results[task] = result
        results_file.write_text(json.dumps(results, indent=2) + "\n")
        check = str(known[task].check)
        passed = result["status"] in nx_affected.PASSED
        elapsed = result.get("seconds")
        timing = f", {elapsed:.1f}s" if isinstance(elapsed, int | float) else ""
        if passed:
            print(
                f"::group::{check}: passed ({task}{timing})\n{result['output']}\n::endgroup::",
                flush=True,
            )
        else:
            print(
                f"{check}: FAILED ({task}{timing}, exit {result['code']})\n{result['output']}",
                flush=True,
            )
        waiting[check].discard(task)
        if not waiting[check]:
            _post_check_status(job, check, results_file)

    parallel = measure_parallelism().nx
    passed = nx_affected.run(tasks, parallel, on_done)
    results_file.write_text(json.dumps(results, indent=2) + "\n")
    timed = sorted(
        (
            (float(r["seconds"]), t)
            for t, r in results.items()
            if isinstance(r.get("seconds"), int | float)
        ),
        reverse=True,
    )
    if timed:
        slowest = ", ".join(f"{t}={s:.1f}s" for s, t in timed[:5])
        print(f"run-job {job} slowest tasks: {slowest}", flush=True)
    ok(f"run-job {job}: {len(tasks)} task(s); {len(planned) - len(tasks)} reused or run by a step")
    return 0 if passed else 1


def _post_check_status(job: str, check: str, results_file: Path) -> None:
    """Post one finished check's status now if it failed; post-statuses at the job's end posts any that did not land."""
    subprocess.run(
        [
            sys.executable, str(HERE / "verdict.py"), "post-statuses", "--job", job,
            "--check", check, "--results", str(results_file),
            "--job-tasks", os.environ.get("JOB_TASKS") or "{}",
            "--reused", os.environ.get("REUSED") or "{}",
            *_post_target(),
        ],
        check=False,
    )  # fmt: skip


def _post_target() -> list[str]:
    if os.environ.get("NO_POST"):
        return ["--no-post"]
    return [
        "--repo", env_required("GITHUB_REPOSITORY"), "--sha", env_required("HEAD_SHA"),
        "--run-id", env_required("GITHUB_RUN_ID"), "--job-id", env_required("JOB_CHECK_RUN_ID"),
    ]  # fmt: skip


# ── dispatch ──────────────────────────────────────────────────────────────

COMMANDS: dict[str, Callable[[list[str]], int]] = {
    "cancel-superseded": cmd_cancel_superseded,
    "rescope": cmd_rescope,
    "parallel": cmd_parallel,
    "run-job": cmd_run_job,
}


def main(argv: list[str]) -> int:
    sub = argv[0] if argv else ""
    command = COMMANDS.get(sub)
    if command is None:
        log(f"runner.py: unknown subcommand '{sub}'")
        log(__doc__ or "")
        return 2
    try:
        return command(argv[1:])
    except (Die, GitHubError) as err:
        print(f"::error::{err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
