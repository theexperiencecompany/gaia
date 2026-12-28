#!/usr/bin/env python3
"""Ask nx which CI checks a change reaches, and write them as detect's outputs.

A CI check is any nx target whose metadata carries `ci.job`: the ci.yml job
that runs it, the commit status it posts as (`ci.check`, `ci.area`), and when
it runs (`ci.events`, `ci.branch`, `ci.reuse`). A task is affected when a file
its inputs name changed. Reached through `changes.sh affected`.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
import contextlib
from dataclasses import dataclass
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
from typing import TypedDict, cast

# Started as a file (changes.sh), which leaves scripts/ci off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import only_checks

REPO_ROOT = Path(__file__).resolve().parents[3]
# The images build.yml publishes; no ci.yml job runs them, so they carry no ci metadata.
IMAGE_TARGET = "docker:build"
RELEASE_TAG_PREFIX = "release:"
# A check that names no events runs on every one; off CI there is no event.
LOCAL_EVENT = "local"
# The nx-ci-status plugin (tools/nx-ci-status) writes each task's result where this names.
RESULTS_ENV = "NX_CI_TASK_RESULTS"
# changes.sh files' sentinel for "scan the whole tree".
FULL_SCAN = "__FULL__"
# A source input names files by extension (apps/api/**/*.py, **/*.{ts,tsx});
# a config input names one file (pyproject.toml) or a whole tree (scripts/ci/**/*).
SOURCE_GLOB = re.compile(r"(?:^|/)\*\.(\w+|\{[\w,]+\})$")
# Past this many files a scoped list costs more to carry in detect's outputs
# (1 MB per job) than a full scan costs to run.
SCOPED_FILES_MAX = 300
# Where detect writes each task's files and a job reads them back. A file, never
# an env var or job output: Linux refuses one env string over 128 KiB
# (MAX_ARG_STRLEN), and a 233-file PR's map was 139,600 bytes.
TASK_FILES_ENV = "TASK_FILES_PATH"
# Precomputed `nx graph --file=...` JSON from detect (downloaded via task-files);
# downstream jobs read check metadata straight from disk with zero nx/Node startup.
NX_GRAPH_ENV = "NX_GRAPH_FILE"
# detect's tier for a master push whose SHA a green merge_group run already checked
# (verdict.py queue-verified): it builds what a deploy ships and publishes what only
# a master push may, and checks nothing the queue checked.
VERIFIED_TIER = "verified"
# detect's tier for a release-please PR: it only bumps versions and the changelog,
# which validate-manifest checks in detect; the merge queue runs the full tier on it.
RELEASE_TIER = "release"
DEPLOY_BRANCH = "master"
# ci.yml's web-build job builds the bundle deploy-web ships; web:build is what opens it,
# and usercontent-worker:build opens deploy-usercontent-worker.
SHIPPING_JOBS = frozenset({"web-build"})
SHIPPED_TASKS = frozenset({"web:build", "usercontent-worker:build"})
# What the graph's projects and targets are made of; a graph of the same files is read, not rebuilt.
GRAPH_SOURCES = (
    "nx.json",
    ".gitignore",
    ".nxignore",
    "pnpm-lock.yaml",
    "pnpm-workspace.yaml",
    "*project.json",
    "*package.json",
    "*Dockerfile*",
    "tools/nx-ci-status/*",
)
# `nx reset` removes it with nx's own cache.
GRAPH_CACHE = REPO_ROOT / ".nx" / "cache" / "gaia-graph"
GRAPH_KEPT_SECONDS = 24 * 3600
# Started directly: `pnpm exec` spends a second of CPU before it gets there.
NX_BIN = REPO_ROOT / "node_modules" / ".bin" / "nx"
# pnpm records a finished install here; the workspace's nx and its plugins are in it.
PNPM_INSTALL_MARKER = REPO_ROOT / "node_modules" / ".modules.yaml"


@dataclass(frozen=True)
class Check:
    """One CI check: an nx task and its target's `metadata.ci`."""

    task: str
    job: str
    # The commit status it posts as, `ci / <area> / <check>`; None for a task that only gates its job.
    check: str | None
    area: str | None
    events: tuple[str, ...] | None
    branch: str | None
    reuse: bool
    # "nx": run-job runs it; "action" or "step": a workflow step of its job does.
    runner: str
    # Where its command runs, so the paths it prints resolve from the repo root.
    cwd: str | None = None
    # The file a finding that names no file:line is pinned to.
    fallback: str | None = None
    # `parallelism: false` with no `shares`: it rewrites tracked files, so nothing runs beside it.
    exclusive: bool = False
    # What it takes for itself (the test services): checks naming the same one run one at a time.
    shares: str | None = None
    # It depends on other tasks (a build chain), so it runs in the one shared nx run.
    chained: bool = False
    # Its target runs a command (not nx:noop), so ci:local can run it where CI runs a step.
    command: bool = True
    # A whole CI job (no check of its own): how to run it on a developer's machine, or why not.
    local: str | None = None
    why_not_local: str | None = None
    # A whole test suite reached by nearly every change: a push runs it only when a changed
    # path starts with one of these (its own code); CI runs it whenever nx reaches it.
    local_paths: tuple[str, ...] = ()
    # It reads the branch's commits, not only its files: a new commit is a new input.
    reads_commits: bool = False

    def runs_on(self, event: str, branch: str | None) -> bool:
        """Say whether it runs on this event and branch."""
        if self.events is not None and event not in self.events:
            return False
        return self.branch is None or self.branch == branch


# Each affected task, with every reason nx gives for reaching it.
Reasons = dict[str, list[dict[str, str]]]


@dataclass(frozen=True)
class Selection:
    tasks: Reasons


def _project(task: str) -> str:
    return task.split(":", 1)[0]


def _target(task: str) -> str:
    return task.split(":", 1)[1]


class NxFailedError(RuntimeError):
    """nx gave no answer: the workspace is not installed, or the command failed and says why."""


def _nx(*args: str, stdin: str | None = None) -> str:
    if not PNPM_INSTALL_MARKER.is_file():
        raise NxFailedError(
            f"node_modules is not installed in {REPO_ROOT}, so nx cannot run. "
            "Run: pnpm install --frozen-lockfile"
        )
    done = subprocess.run(
        [str(NX_BIN), *args],
        input=stdin,
        cwd=REPO_ROOT,
        env={
            **os.environ,
            "NX_NO_CLOUD": "true",
            "NX_DAEMON": os.environ.get("NX_DAEMON", "false"),
            "NX_ISOLATE_PLUGINS": "false",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode == 0:
        return done.stdout
    said = (done.stderr + done.stdout).strip()
    raise NxFailedError(f"`nx {' '.join(args)}` exited {done.returncode}:\n{said}")


class CiMetadata(TypedDict, total=False):
    """A target's `metadata.ci`, which makes it a CI check."""

    job: str
    check: str
    area: str
    events: list[str]
    branch: str
    reuse: bool
    runner: str
    fallback: str
    shares: str
    local: str
    why_not_local: str
    local_paths: list[str]
    reads_commits: bool


class TargetMetadata(TypedDict, total=False):
    ci: CiMetadata


# The run-commands options _launch reproduces; a target with any other still goes through nx.
DIRECT_OPTIONS = frozenset({"command", "cwd", "env"})


class Options(TypedDict, total=False):
    command: str
    cwd: str
    env: dict[str, str]


class Target(TypedDict, total=False):
    executor: str
    options: Options
    metadata: TargetMetadata
    parallelism: bool
    dependsOn: list[object]
    inputs: list[object]


class NodeData(TypedDict, total=False):
    targets: dict[str, Target]
    tags: list[str]


class Node(TypedDict):
    data: NodeData


def _graph_key() -> str:
    listed = subprocess.run(
        ["git", "ls-files", "-z", "-co", "--exclude-standard", "--", *GRAPH_SOURCES],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    digest = hashlib.sha256()
    for name in sorted(set(listed.split("\0"))):
        path = REPO_ROOT / name
        if name and path.is_file():
            digest.update(f"{name}\0".encode() + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _generate_graph(path: Path) -> str:
    """Have nx write the graph to path, never a pipe its exit can cut, and return what it wrote."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written beside it and moved: another run may be reading it. nx wants the .json suffix.
    partial = path.with_name(f"{os.getpid()}.partial.json")
    _nx("graph", f"--file={partial}")
    text = partial.read_text()
    partial.replace(path)
    return text


def _cached_graph() -> str:
    """Return the graph of the project files as they are, generating it only when they changed."""
    key = _graph_key()
    path = GRAPH_CACHE / f"{key}.json"
    with contextlib.suppress(FileNotFoundError):
        return path.read_text()
    text = _generate_graph(path)
    if _graph_key() != key:
        # Edited while nx read them: right for this run, but not what the key names.
        path.unlink(missing_ok=True)
        return text
    for old in path.parent.glob("*.json"):
        # By age, never by key: a run beside this one may be about to read its own.
        with contextlib.suppress(FileNotFoundError):
            if time.time() - old.stat().st_mtime > GRAPH_KEPT_SECONDS:
                old.unlink()
    return text


@functools.cache
def _graph() -> dict[str, Node]:
    """Read the project graph's nodes: the file CI's detect handed over, else this checkout's own."""
    handed = os.environ.get(NX_GRAPH_ENV)
    if handed:
        text = Path(handed).read_text() if Path(handed).is_file() else _generate_graph(Path(handed))
    else:
        text = _cached_graph()
    return cast("dict[str, Node]", json.loads(text)["graph"]["nodes"])


@functools.cache
def checks() -> dict[str, Check]:
    """Every CI check in the workspace, by task, read from the project graph."""
    found: dict[str, Check] = {}
    for project, node in _graph().items():
        for target, spec in node["data"]["targets"].items():
            ci = (spec.get("metadata") or {}).get("ci") or {}
            if not ci.get("job"):
                continue
            task = f"{project}:{target}"
            found[task] = Check(
                task=task,
                job=ci["job"],
                check=ci.get("check"),
                area=ci.get("area"),
                events=tuple(ci["events"]) if ci.get("events") else None,
                branch=ci.get("branch"),
                reuse=ci.get("reuse", True),
                runner=ci.get("runner", "nx"),
                cwd=(spec.get("options") or {}).get("cwd"),
                fallback=ci.get("fallback"),
                exclusive=spec.get("parallelism") is False and not ci.get("shares"),
                shares=ci.get("shares"),
                chained=bool(spec.get("dependsOn")),
                command=spec.get("executor") != "nx:noop",
                local=ci.get("local"),
                why_not_local=ci.get("why_not_local"),
                local_paths=tuple(ci.get("local_paths", ())),
                reads_commits=ci.get("reads_commits", False),
            )
    return found


def env_inputs() -> list[str]:
    """Name every environment variable nx.json or a target declares as an input."""
    names: set[str] = set()
    pending: list[object] = [json.loads((REPO_ROOT / "nx.json").read_text())]
    pending += [
        t.get("inputs", []) for n in _graph().values() for t in n["data"]["targets"].values()
    ]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if isinstance(name := value.get("env"), str):
                names.add(name)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return sorted(names)


def tracked_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [f for f in out.splitlines() if (REPO_ROOT / f).is_file()]


def explain(targets: list[str], range_args: list[str], stdin: str | None = None) -> Reasons:
    """Ask nx which tasks of these targets a range reaches, each with why."""
    # A file, as for the graph above: nx prints --explain=stdout with console.log
    # and then calls process.exit, and on the box the read came back cut at 8192 bytes.
    with tempfile.TemporaryDirectory() as scratch:
        written = Path(scratch) / "explain.json"
        _nx("affected", "-t", *targets, f"--explain={written}", *range_args, stdin=stdin)
        explained = json.loads(written.read_text())
    assert isinstance(explained, dict)
    affected = cast("Reasons", explained["affected"])
    return affected


def select(range_args: list[str], stdin: str | None = None) -> Selection:
    known = checks()
    targets = sorted({_target(task) for task in known} | {IMAGE_TARGET})
    affected = explain(targets, range_args, stdin)
    return Selection(
        tasks={
            task: reasons
            for task, reasons in affected.items()
            if task in known or _target(task) == IMAGE_TARGET
        }
    )


def exact_runs(tasks: list[str]) -> list[tuple[list[str], list[str]]]:
    """Split tasks into nx run-many calls whose projects × targets is exactly those tasks.

    run-many runs every target on every project it names, so targets go
    together only when they run on the same projects.
    """
    by_target: dict[str, set[str]] = {}
    for task in tasks:
        project, target = task.split(":", 1)
        by_target.setdefault(target, set()).add(project)
    by_projects: dict[frozenset[str], list[str]] = {}
    for target, projects in by_target.items():
        by_projects.setdefault(frozenset(projects), []).append(target)
    return sorted((sorted(projects), sorted(targets)) for projects, targets in by_projects.items())


class _TaskResultOptional(TypedDict, total=False):
    seconds: float


class TaskResult(_TaskResultOptional):
    """One task's result as the nx-ci-status plugin writes it."""

    status: str
    code: int
    output: str


# The nx task statuses that mean the check passed (a cache hit replays a pass).
PASSED = frozenset({"success", "local-cache", "local-cache-kept-existing", "remote-cache"})
# Called with each task's result the moment it has one.
OnDone = Callable[[str, TaskResult], None]


# Longest known checks per job: launched first instead of alphabetical tail (e.g. web:type-check).
HEAVY_FIRST_ORDER = {
    task: rank
    for rank, task in enumerate(
        (
            "web:type-check",
            "ci:duplicates",
            "ci:dead-code",
            "api:type-check",
            "ci:custom-lints",
            "ci:typed-boundaries",
            "ci:lint-imports",
            "voice-agent:type-check",
            "ci:types",
            "ci:circular",
            "ci:design",
            "ci:biome",
            "ci:deps",
        )
    )
}


def run(tasks: list[str], parallel: int, on_done: OnDone) -> bool:
    """Run exactly `tasks` through nx, hand each result to `on_done` as it lands; True when all pass.

    A task that writes tracked files runs first, alone. Build chains share one
    nx run-many, so a dependency two of them need builds once. Every other task
    runs on its own, `parallel` at a time, so its result is not held
    until the slowest check ends; those that share a resource take one of those
    turns together, one after another. on_done is called under one lock.
    """
    known = checks()
    exclusive = [t for t in tasks if known[t].exclusive]
    chained = [t for t in tasks if known[t].chained and not known[t].exclusive]
    sharing: dict[str, list[str]] = {}
    alone: list[list[str]] = []
    for task in tasks:
        if task in exclusive or task in chained:
            continue
        shared = known[task].shares
        if shared is None:
            alone.append([task])
        else:
            sharing.setdefault(shared, []).append(task)
    alone.sort(
        key=lambda group: (HEAVY_FIRST_ORDER.get(group[0], len(HEAVY_FIRST_ORDER)), group[0])
    )
    # First, because a group is the longest turn: started last, it would run on past the rest.
    turns = [*sharing.values(), *alone]
    lock = threading.Lock()

    def report(task: str, result: TaskResult) -> None:
        with lock:
            on_done(task, result)

    # Lists, not generators: all() would stop running checks at the first red one.
    outcomes = [_run_one(t, report) for t in exclusive]
    if chained:
        outcomes.append(_run_many(chained, parallel, report))
    with ThreadPoolExecutor(max_workers=max(parallel, 1)) as pool:
        for turn in pool.map(lambda group: [_run_one(t, report) for t in group], turns):
            outcomes += turn
    return all(outcomes)


def _launch(task: str) -> tuple[list[str], Path, dict[str, str]]:
    """Return the argv, directory and environment that run one task.

    A target that is one shell command starts without nx, whose own start is ~3 s of CPU for a
    check that takes 0.2 s. It gets what nx's run-commands gives it: the repo root's name, and
    the node_modules/.bin of its directory and every one above it on PATH.
    """
    project, target = task.split(":", 1)
    spec = _graph()[project]["data"]["targets"][target]
    options = spec.get("options") or {}
    if spec.get("executor") != "nx:run-commands" or not options.keys() <= DIRECT_OPTIONS:
        argv = [str(NX_BIN), "run", task, "--output-style=stream-without-prefixes"]
        return argv, REPO_ROOT, {**os.environ, "NX_NO_CLOUD": "true"}
    cwd = REPO_ROOT / options.get("cwd", "")
    above = [cwd, *cwd.parents]
    bins = [str(d / "node_modules/.bin") for d in above[: above.index(REPO_ROOT) + 1]]
    env = {
        **os.environ,
        "NX_WORKSPACE_ROOT": str(REPO_ROOT),
        "PATH": os.pathsep.join([*bins, os.environ["PATH"]]),
        **options.get("env", {}),
    }
    return ["sh", "-c", options["command"]], cwd, env


def _run_one(task: str, report: OnDone) -> bool:
    argv, cwd, env = _launch(task)
    started = time.monotonic()
    proc = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    elapsed = round(time.monotonic() - started, 2)
    status = "success" if proc.returncode == 0 else "failure"
    report(
        task,
        {"status": status, "code": proc.returncode, "output": proc.stdout, "seconds": elapsed},
    )
    return proc.returncode == 0


def _run_many(tasks: list[str], parallel: int, report: OnDone) -> bool:
    """Run tasks in nx run-many calls; the nx-ci-status plugin hands back each task's result."""
    passed = True
    with tempfile.TemporaryDirectory() as scratch:
        for index, (projects, targets) in enumerate(exact_runs(tasks)):
            part = Path(scratch) / f"{index}.json"
            proc = subprocess.run(
                [
                    str(NX_BIN), "run-many",
                    "-p", ",".join(projects), "-t", ",".join(targets),
                    # stream: static replays a task's output in one write that process.exit() truncates.
                    f"--parallel={parallel}", "--output-style=stream",
                ],
                cwd=REPO_ROOT,
                env={**os.environ, RESULTS_ENV: str(part), "NX_NO_CLOUD": "true"},
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                check=False,
            )  # fmt: skip
            found = cast(
                "dict[str, TaskResult]", json.loads(part.read_text()) if part.is_file() else {}
            )
            for task in (f"{p}:{t}" for p in projects for t in targets):
                # A task nx never started has no result: its run's output is all there is.
                unstarted: TaskResult = {
                    "status": "failure",
                    "code": proc.returncode or 1,
                    "output": proc.stdout,
                }
                report(task, found.get(task) or unstarted)
            passed = passed and proc.returncode == 0
    return passed


def job_tasks(selection: Selection, event: str, branch: str | None) -> dict[str, list[str]]:
    """Each ci.yml job's affected checks that run on this event and branch."""
    known = checks()
    jobs: dict[str, list[str]] = {}
    for task in sorted(selection.tasks):
        check = known.get(task)
        if check and check.runs_on(event, branch):
            jobs.setdefault(check.job, []).append(task)
    return jobs


def release_groups(selection: Selection) -> list[str]:
    """Name the release groups (a project's release:<group> tag) with an affected image, the ones build.yml publishes."""
    nodes = _graph()
    tags = {
        tag
        for task in selection.tasks
        if _target(task) == IMAGE_TARGET
        for tag in nodes[_project(task)]["data"].get("tags", [])
    }
    return sorted(
        tag.removeprefix(RELEASE_TAG_PREFIX) for tag in tags if tag.startswith(RELEASE_TAG_PREFIX)
    )


def task_files(selection: Selection) -> dict[str, str | list[str]]:
    """Map each affected task to the changed files it reads, or FULL_SCAN.

    A task reached through a config, manifest or the CI harness rather than a
    source glob changed no file it would be scoped to, so it scans the whole
    tree; so does one whose list outgrows SCOPED_FILES_MAX.
    """
    scoped: dict[str, str | list[str]] = {}
    for task, reasons in selection.tasks.items():
        files = sorted(r["file"] for r in reasons if _is_source(r))
        whole = len(files) < len(reasons) or len(files) > SCOPED_FILES_MAX
        scoped[task] = FULL_SCAN if whole else files
    return scoped


def _is_source(reason: dict[str, str]) -> bool:
    return reason.get("kind") == "input-file" and bool(
        SOURCE_GLOB.search(reason.get("pattern", ""))
    )


def _publishes(check: Check) -> bool:
    """Say whether only a master push runs this check: it publishes, so no queue run did it."""
    return check.events == ("push",) and check.branch == DEPLOY_BRANCH


def _shipping(check: Check | None, task: str) -> bool:
    return task in SHIPPED_TASKS or (
        check is not None and (check.job in SHIPPING_JOBS or _publishes(check))
    )


def outputs(
    selection: Selection,
    event: str,
    branch: str | None,
    tier: str = "",
    passed_jobs: frozenset[str] = frozenset(),
    only: list[str] | None = None,
) -> dict[str, str]:
    """Build detect's outputs; a job reads each as the same name upper-cased, and ci:local sets them too.

    passed_jobs are the ones a manual run does not start again (verdict.py passed-jobs);
    only names the checks to run when the run is limited to some (lib/only_checks.py).
    """
    known = checks()
    jobs = job_tasks(selection, event, branch)
    tasks = sorted(selection.tasks)
    owner = {task: check.job for task, check in known.items()}
    if passed_jobs:
        jobs = {job: listed for job, listed in jobs.items() if job not in passed_jobs}
        tasks = [task for task in tasks if owner.get(task) not in passed_jobs]
    if only:
        named = only_checks.jobs(only, set(owner.values()))
        jobs = {job: listed for job, listed in jobs.items() if job in named}
        tasks = [task for task in tasks if owner.get(task) in named]
    if tier == RELEASE_TIER:
        jobs, tasks = {}, []
    if tier == VERIFIED_TIER:
        tasks = [task for task in tasks if _shipping(known.get(task), task)]
        jobs = {
            job: kept
            for job, listed in jobs.items()
            if (kept := [t for t in listed if job in SHIPPING_JOBS or _publishes(known[t])])
        }
    image_tasks = [t for t in sorted(selection.tasks) if _target(t) == IMAGE_TARGET]
    return {
        "tasks": json.dumps(tasks),
        "jobs": json.dumps(sorted(jobs)),
        "job_tasks": json.dumps(jobs),
        "release_groups": json.dumps(release_groups(selection)),
        "image_tasks": json.dumps(image_tasks),
    }


def omit_reused_jobs(published: dict[str, str], reused: Mapping[str, str]) -> dict[str, str]:
    """Drop grouped jobs whose every check is already in reused so they never boot a runner.

    detect uploads ci-checks-reused.json so reuse anchors still survive across subsequent pushes.
    """
    if not reused:
        return published
    known = checks()
    jobs = cast("dict[str, list[str]]", json.loads(published["job_tasks"]))
    kept = {
        job: listed
        for job, listed in jobs.items()
        if not all(
            known[t].runner == "nx" and known[t].check in reused for t in listed if t in known
        )
    }
    return {**published, "jobs": json.dumps(sorted(kept)), "job_tasks": json.dumps(kept)}


def _first_reason(reasons: list[dict[str, str]]) -> str:
    first = reasons[0]
    more = f" (+{len(reasons) - 1} more)" if len(reasons) > 1 else ""
    return f"{first.get('file') or first['kind']}{more}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--all", action="store_true", help="every task, as on a dispatch")
    scope.add_argument("--base", help="the revision the change is measured from")
    # No --head: nx measures the working tree, uncommitted and untracked files included.
    parser.add_argument("--head")
    parser.add_argument(
        "--files-for",
        metavar="TASK",
        help="print one task's files, or FULL_SCAN; read from $TASK_FILES_PATH (detect's) when set",
    )
    opts = parser.parse_args()

    range_args = (
        ["--stdin"]
        if opts.all
        else [f"--base={opts.base}", *([f"--head={opts.head}"] if opts.head else [])]
    )
    # Read, not passed as arguments: pnpm overflows its call stack past about 14,000 of them.
    stdin = "\n".join(tracked_files()) if opts.all else None
    if opts.files_for:
        from_detect = os.environ.get(TASK_FILES_ENV)
        # Set but unreadable is a broken handoff, not a reason to ask nx again.
        scoped = (
            json.loads(Path(from_detect).read_text())
            if from_detect
            else task_files(select(range_args, stdin))
        )
        entry = scoped.get(opts.files_for, [])
        sys.stdout.write(
            f"{entry}\n" if isinstance(entry, str) else "".join(f"{f}\n" for f in entry)
        )
        return 0

    selection = select(range_args, stdin)
    target = os.environ.get(TASK_FILES_ENV)
    if target:
        target_path = Path(target)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(json.dumps(task_files(selection)))
    published = omit_reused_jobs(
        outputs(
            selection,
            # CI_EVENT: ci.yml names a gitea-mq branch push merge_group (lib/github.py ci_event).
            os.environ.get("CI_EVENT") or os.environ.get("GITHUB_EVENT_NAME", LOCAL_EVENT),
            os.environ.get("GITHUB_REF_NAME"),
            os.environ.get("CI_TIER", ""),
            frozenset(json.loads(os.environ.get("PASSED_JOBS") or "[]")),
            only_checks.requested(),
        ),
        cast("dict[str, str]", json.loads(os.environ.get("REUSED") or "{}")),
    )
    lines = "".join(f"{key}={value}\n" for key, value in published.items())
    sink = os.environ.get("GITHUB_OUTPUT")
    if sink:
        with open(sink, "a", encoding="utf-8") as out:
            out.write(lines)
    else:
        sys.stdout.write(lines)

    print(
        f"::group::{len(selection.tasks)} affected task(s), each with the first file that reached it"
    )
    for task, reasons in sorted(selection.tasks.items()):
        print(f"{task} <- {_first_reason(reasons)}")
    print("::endgroup::")
    jobs = ", ".join(json.loads(published["jobs"])) or "none"
    print(f"affected: {len(selection.tasks)} task(s); jobs with work: {jobs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
