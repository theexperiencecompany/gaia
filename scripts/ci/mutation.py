#!/usr/bin/env python3
"""mutation.py — mutation testing: would the suite notice if this code were wrong?

Subcommands:
  matrix                   Emit the changed app modules + their test files as
                           JSON — the input `plan` and `local` fan out from.
                           Fails loudly when changed app code has no test.
  history                  Download the durations and proofs the newest merge-queue
                           batch runs (`gitea-mq/` branches) uploaded into
                           $MUTATION_HISTORY_DIR, for plan.
  plan                     Emit the lane's GitHub Actions matrix — as many
                           shards as the cost (measured on an earlier batch
                           run, else estimated) needs to fit
                           SHARD_BUDGET_SECONDS each (the fewest that fit, at
                           most MAX_SHARDS), balanced by cost. A module over
                           the budget is split by changed line into parts that
                           pack like modules. Writes shards (the labels),
                           shard_defs and count to $GITHUB_OUTPUT.
  shard                    Run every module in $GROUP, in order, each under a
                           cap derived from its cost and the shard's deadline;
                           the exit code is the last failing module's.
  module <mod> [tests] [ranges] [scope i/k]
                           Mutate ONE module with mutmut and require the suite
                           to kill every mutant on the PR's changed lines.
                           This is the engine both `shard` and `local` drive.
                           A part mutates only `scope` and is judged against
                           `ranges`; its verdict is lane mutation/<mod>/part-i-of-k.
  local [modules...]       Run the whole gate on this machine exactly as the
                           lane runs it, sized to the free CPU and memory. With no
                           modules it runs the changed ones, less the lines a
                           local run already proved clean; named ones always run.
                           Starts this machine's test services when a module needs
                           them. Logs
                           under verify-logs/mutation/; a module with survivors
                           has its survivors view printed (`mise mutation:one`).
  batch                    Mutate every module in $GROUP in ONE process, so they
                           share the app import and the setup passes, and record
                           each module it can judge into MUTATION_VERDICT_DIR.
                           `local` drives it, and gives any module it left
                           unrecorded a run of its own.
  survivors <verdict|dir|shard.log> [--json]
                           Print every surviving mutant from a shard artifact:
                           `file:line`, the one-line change, its full diff and
                           the mapped tests. This is what a red gate is asking
                           you to change — no need to reverse-engineer mutmut.
  replay <verdict|dir|shard.log> <mutant-id|file.py:LINE>
                           Re-apply ONE survivor's diff to a scratch copy of
                           apps/api and run that module's mapped tests.

Env contract:
  matrix  none directly; delegates the diff to `changes.sh files py`.
  history GITHUB_REPOSITORY, MUTATION_HISTORY_DIR, GH_TOKEN (GITHUB_API_URL).
  plan    GITHUB_OUTPUT (stdout-only when unset), MUTATION_HISTORY_DIR.
  shard   GROUP (required, compact JSON array of {module,testfiles,ranges,mutants}
          plus scope and part for a part); MUTMUT_CAP_SECONDS (operator: every
          module gets this cap and the shard deadline becomes their sum);
          SHARD_LOG (shard.log), GITHUB_STEP_SUMMARY. Writes <shard>.verdict.json
          beside the log (the replay artifact), <shard>.durations.json (each
          finished module's seconds, which the next plan reads), <shard>.lower-bounds.json
          (the cap each module stopped at its own cap ran for), <shard>.proofs.json (the lines it
          found clean, which the next plan does not mutate again) and one verdict per module through
          `verdict.py emit` into the directory `verdict.py dir` reports.
  module  MUTMUT_WORKDIR_BASE, MUTMUT_MAX_CHILDREN, MUTMUT_KEEP_WORKDIR,
          MUTATION_VERDICT_DIR (where the module RECORD lands),
          MUTMUT_CAP_SECONDS (the cap the shard gave this module).
  local   MUTATION_JOBS, MUTATION_CPU_BUDGET, MUTMUT_MAX_CHILDREN,
          MUTMUT_CAP_SECONDS (as for shard: run a module past the CI deadline).
  survivors none.
  replay  none.

Every exit path of `module` ends in one `Outcome`, and the record it writes is
the module's verdict: the shard reads those records, never its own log. A
missing record means the module was killed or crashed, and says so.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Callable, Generator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
import dataclasses
from dataclasses import dataclass, field
from enum import StrEnum
import fcntl
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from types import FrameType
from typing import IO, cast
import urllib.parse
from urllib.parse import urlparse

from lib import local_store, mutation_report as report
from lib.github import GitHub, GitHubError, field_of, records

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
API_ROOT = REPO_ROOT / "apps" / "api"
LIB = SCRIPT_DIR / "lib"
# What lib/mutation_matrix.py --scope prints for a module exclusion() leaves out.
EXCLUDED_SCOPE = "excluded"

# The most shards a plan makes, far under GitHub's 256-job matrix limit (a
# matrix over it is refused, and a skipped lane counts as a pass).
MAX_SHARDS = 24
# Shards that run at once: ci.yml's test-mutation max-parallel. Equal to
# MAX_SHARDS, so every shard a plan makes starts together on the Team plan's 60
# hosted jobs.
MUTATION_WAVE = 24
POOLS = ("unit", "services")
# The one test tier that needs live Postgres and Redis: `plan` groups by it and
# `shard` re-derives its own pool from it, through `needs_services`.
SERVICES_TIER = "tests/contracts/"

# A module's cost in shard seconds. Unit: a flat setup, then one pytest session per mutant,
# fitted to #1799's 212 graded modules (runs 43665639573, 43677307541).
MODULE_OVERHEAD_SECONDS = 20
UNIT_SECONDS_PER_MUTANT = 0.30
# Services: mutmut runs the module's whole mapped suite twice before any mutant (stats, then
# clean), and each mutant then re-runs MUTANT_PASS_SHARE of it. One pass of the suite takes a
# base plus a per-file term. Fitted to batch 55's services shards (run 50710729247), where the
# flat unit formula under-estimated them 4-7x; a mild over-estimate is the safe side.
SERVICES_PASS_BASE_SECONDS = 30
SERVICES_PASS_SECONDS_PER_TEST_FILE = 6
SERVICES_SETUP_PASSES = 2
SERVICES_MUTANT_PASS_SHARE = 0.07
# The step's 30-minute timeout less the log tail and report: the shard starts
# no module it cannot finish by then, so the step never kills it unreported.
SHARD_DEADLINE_SECONDS = 1680
# What the plan aims to fit in one shard: setup plus 200 s keeps multi-module
# mutation runs around ~3 min across parallel shards (up to MAX_SHARDS=24).
SHARD_BUDGET_SECONDS = 200
# Every part pays mutmut's stats and clean-test passes again (~550 s on a 24-file
# contract module), so cutting a module finer past this only adds setup: todos.py went
# 49 parts, then 174, on #2232, each part a few mutants behind 9 minutes of setup.
MAX_PARTS = 12
# mutmut's cap inside a module: CAP_FACTOR x its estimate, never under the old
# fixed 720 s, never past what the deadline leaves after wrap-up.
CAP_FACTOR = 3
MUTMUT_CAP_FLOOR_SECONDS = 720
MUTMUT_CAP_ENV = "MUTMUT_CAP_SECONDS"
# Copy, results and classify around the mutmut run: the outer kill is the cap
# plus this, and a module needs a floor's worth of deadline left to start.
MODULE_WRAPUP_SECONDS = 180
MIN_MODULE_CAP_SECONDS = 120
KILLED_BY_CAP = 137
MUTMUT_TIMED_OUT = 124
# Of the memory this shard may use, the share split between mutmut and its
# mutant workers. A mutant that loops while a test fake grows (conversation/
# step.py on #1799: 1.1 GB to 8 GB in 50 s) gets MemoryError and is killed,
# instead of OOM-killing the runner ("received a shutdown signal").
MUTANT_MEMORY_SHARE = 0.8
CGROUP_ROOT = Path("/sys/fs/cgroup")
# What a shard measured, uploaded as its own small artifact so `history` never
# downloads the multi-MB shard logs; the newest of this many earlier runs wins.
DURATIONS_ARTIFACT = "mutation-durations"
DURATIONS_FILE = "shard.durations.json"
HISTORY_RUNS = 5
# gitea-mq's batch branches (`gitea-mq/batch/N`): the runs whose proofs the next batch reuses.
QUEUE_BRANCH_PREFIX = "gitea-mq/"
MANUAL_EVENT = "workflow_dispatch"
# A run that never finished its shards uploaded nothing worth downloading.
UNMEASURED_CONCLUSIONS = frozenset({"cancelled", "skipped"})
# The lines a shard proved clean, by module (LineProof): plan reads them from the same history
# and does not mutate them again.
PROOFS_SUFFIX = ".proofs.json"
# A run stopped at its own derived cap measured only a floor: {label: {seconds, mutants}}.
# plan costs the module at no less than that rate, so the next split cuts it finer.
LOWER_BOUNDS_SUFFIX = ".lower-bounds.json"
# Outside a module and its mapped tests, what still decides whether those tests kill a mutant:
# the engine that grades mutants, and the shared test catalog and dependency pins.
PROOF_SHARED_INPUTS = (
    "scripts/ci/mutation.py",
    "scripts/ci/lib/mutation_gap.py",
    "scripts/ci/lib/mutation_report.py",
    "scripts/test/mutation_classify.py",
    "uv.lock",
    "apps/api/pytest.ini",
    "apps/api/tests/helpers.py",
    "apps/api/tests/factories.py",
    "apps/api/tests/hypothesis_profiles.py",
    "apps/api/tests/offline_env.py",
    "apps/api/tests/_harness/forks.py",
)
# The patches `run_mutmut` imports into every mutmut child: all of scripts/test/mutmut_*.py.
MUTMUT_HELPERS_GLOB = "scripts/test/mutmut_*.py"
# Per-mutant pytest timeout; timeout_func_only keeps fixture setup (a 30-40 s
# app build when cold sessions start together) off the test's own budget.
MUTANT_TEST_TIMEOUT = 120
PLUGIN_FENCE = (
    '-m "not composio and not model_onboarding and not schemathesis" --strict-markers '
    "-p no:opik -p no:langsmith_plugin -p no:schemathesis"
)
PLAIN_RUN_ADDOPTS = f"addopts={PLUGIN_FENCE} --timeout=300"
LOCAL_LOG_DIR = Path("verify-logs/mutation")
# A wide local run's lanes each take two mutant workers: a module's startup is serial.
LOCAL_WORKERS_PER_LANE = 2
# Measured: a lane's mutmut process holds ~0.5 GB and each forked worker ~0.15 GB more.
LOCAL_LANE_MEMORY_BYTES = 2 * 1024**3
# Worker ids the services lanes share out, one per mutant child: test-services.sh makes 16
# RabbitMQ vhosts, gw0 being the unit lanes'.
LOCAL_SERVICES_WORKERS = 15
LOCAL_MAX_SERVICES_LANES = 7
# Held for a whole local run: each run clears LOCAL_LOG_DIR, which a second one would do mid-run.
LOCAL_LOCK = Path("verify-logs/mutation.lock")
# Below the editor and the browser: a push's mutants must not freeze the laptop.
LOCAL_NICENESS = 10
# Modules one process mutates together. Their passes are remembered when it ends, so this is
# also the most a stopped run loses.
LOCAL_BATCH_MODULES = 20
# What mutmut prints once its passes over the unmutated code are behind it.
MUTANTS_STARTED = "Running mutation testing"
SHARD_LOG_TAIL_BYTES = 200_000
TMPFS = Path("/dev/shm")
TMPFS_MIN_FREE_BYTES = 1 << 30

# mutmut's statuses: only killed and survived are a verdict, the rest count.
COUNTED_STATUSES = frozenset(
    {
        "killed",
        "survived",
        "suspicious",
        "no tests",
        "not checked",
        "timeout",
        "segfault",
        "skipped",
        "caught by type check",
    }
)
# scripts/test/mutmut_in_test_marker.py leaves one file here per mutant child
# killed inside a test body: a real timeout.
IN_TEST_DIR = "mutants-killed-in-test"
IN_TEST_DIR_ENV = "MUTMUT_IN_TEST_DIR"
# scripts/test/mutmut_worker_slot.py locks one file here per running mutant child, which
# becomes that child's xdist worker id: its own Redis DB, Mongo and Postgres databases.
WORKER_SLOT_DIR = "worker-slots"
# Sizes the suite's Redis DB block; a child count past it would share a DB.
REDIS_DBS_MODULE = "apps/api/tests/redis_dbs.py"
WORKER_SLOT_DIR_ENV = "MUTMUT_WORKER_SLOT_DIR"
# numpy's and scipy's OpenBLAS each reserve a buffer pool per core (1 GB on a 16-core box,
# never resident) that RLIMIT_DATA counts; parallel mutant children want no pool anyway.
SINGLE_THREADED_NATIVE_POOLS = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
# ModuleWork.label of one part of a split module, as shard.durations.json keys it.
_PART_LABEL = re.compile(r"(?P<module>\S+) \(part (?P<part>\d+)/(?P<parts>\d+)\)")
_RESULT_LINE = re.compile(r"^\s+(?P<name>\S+__mutmut_\d+): (?P<status>.+)$")
_TIMED_OUT_TEST = re.compile(r"^(FAILED|ERROR) .*Failed: Timeout \(>", re.MULTILINE)
# A test pytest -vv reports red before any mutant ran: the stats run's tests fail on clean code.
_FAILED_TEST = re.compile(r"^(\S+::\S+) (?:FAILED|ERROR)\b", re.MULTILINE)
CLASSIFIER_KINDS = ("EQUIV", "CHANGED", "UNCHANGED", "LOGGING", "LINTED")


class Status(StrEnum):
    """A module's outcome, in this lane's own vocabulary (mutation_report.CONTRACT_STATUS)."""

    PASS = "pass"
    SURVIVORS = "survivors"
    GAP = "gap"
    SKIP = "skip"
    TIMED_OUT = "timed_out"
    ERROR = "error"


# The outcomes of a run that graded its mutants: only their seconds are the module's cost.
GRADED = frozenset({Status.PASS, Status.SURVIVORS, Status.GAP})


class RunFailure(StrEnum):
    """Why a non-zero mutmut run ended, as mutmut itself prints it."""

    NO_COVERING_TEST = "could not find any test case for any mutant"
    CLEAN_RUN_FAILED = "Failed to run clean test"
    BAD_TEST_COMMAND = "BadTestExecutionCommandsException"
    IMPORT_TIME_SELF_CALL = "No such file or directory: '<frozen importlib._bootstrap>'"


@dataclass(frozen=True)
class ModuleWork:
    """One module the lane mutates: its mapped tests and the PR's changed line ranges."""

    module: str
    testfiles: tuple[str, ...]
    ranges: str
    mutants: int
    # Seconds an earlier batch run took on the module; None plans from the estimate.
    measured: float | None = None
    # Seconds an earlier run stopped at its cap shows this takes at least; cost never goes below it.
    at_least: float | None = None
    # Estimated mutants starting on each changed line, (line, count): what `split` cuts by.
    mutant_lines: tuple[tuple[int, int], ...] = ()
    # A split module's part mutates only the changed lines in `scope`, a disjoint slice of
    # `ranges`; its survivors are still judged against all of `ranges`. "" for a whole module.
    scope: str = ""
    part: int = 1
    parts: int = 1
    # Earlier runs proved the module's other changed lines, so its seconds are not the module's.
    is_rest: bool = False

    @property
    def needs_services(self) -> bool:
        return any(f.startswith(SERVICES_TIER) for f in self.testfiles)

    @property
    def part_label(self) -> str:
        """Return "i/k" for piece i of the k that hold the lines to mutate, or "" for a whole module."""
        return f"{self.part}/{self.parts}" if self.scope else ""

    @property
    def label(self) -> str:
        return f"{self.module} (part {self.part_label})" if self.part_label else self.module

    @property
    def pass_seconds(self) -> float:
        """Return the seconds one run of this module's mapped suite takes (services only)."""
        return (
            SERVICES_PASS_BASE_SECONDS + len(self.testfiles) * SERVICES_PASS_SECONDS_PER_TEST_FILE
        )

    @property
    def setup_seconds(self) -> float:
        """Return what the module (or each part of it) spends before its first mutant."""
        if not self.needs_services:
            return MODULE_OVERHEAD_SECONDS
        return MODULE_OVERHEAD_SECONDS + SERVICES_SETUP_PASSES * self.pass_seconds

    @property
    def cost(self) -> float:
        """Return the shard seconds this module takes: as measured, else estimated, never under at_least."""
        return max(self._base_cost, self.at_least or 0.0)

    @property
    def _base_cost(self) -> float:
        if self.measured is not None:
            return self.measured
        if not self.needs_services:
            return MODULE_OVERHEAD_SECONDS + self.mutants * UNIT_SECONDS_PER_MUTANT
        return self.setup_seconds + self.mutants * SERVICES_MUTANT_PASS_SHARE * self.pass_seconds

    @property
    def mutmut_cap(self) -> int:
        """Return mutmut's cap for this module, before the shard's deadline shrinks it."""
        scaled = max(CAP_FACTOR * self.cost, MUTMUT_CAP_FLOOR_SECONDS)
        return int(min(scaled, SHARD_DEADLINE_SECONDS - MODULE_WRAPUP_SECONDS))

    def proof_key(self) -> str:
        """Hash what a clean verdict rests on beside the changed lines: change any of it and none is proven."""
        tests = [API_ROOT / test for test in self.testfiles]
        conftests = {
            directory / "conftest.py"
            for test in tests
            for directory in test.parents
            if directory.is_relative_to(API_ROOT / "tests")
        }
        inputs = sorted(
            {
                API_ROOT / self.module,
                *tests,
                *conftests,
                *(REPO_ROOT / shared for shared in PROOF_SHARED_INPUTS),
                *REPO_ROOT.glob(MUTMUT_HELPERS_GLOB),
            }
        )
        digest = hashlib.sha256()
        for path in inputs:
            digest.update(f"\0{path.relative_to(REPO_ROOT)}\0".encode())
            digest.update(path.read_bytes() if path.is_file() else b"<absent>")
        return digest.hexdigest()

    @classmethod
    def from_matrix(cls, item: dict[str, object]) -> ModuleWork:
        testfiles = item["testfiles"]
        if not isinstance(testfiles, list):
            raise ValueError(f"testfiles of {item['module']} is not a list")
        mutant_lines = item["mutant_lines"]
        if not isinstance(mutant_lines, list):
            raise ValueError(f"mutant_lines of {item['module']} is not a list")
        return cls(
            module=str(item["module"]),
            testfiles=tuple(str(f) for f in testfiles),
            ranges=_compact(item["changed_lines"]),
            mutants=int(str(item["mutants"])),
            mutant_lines=tuple(
                (int(line), int(count)) for line, count in cast("list[list[int]]", mutant_lines)
            ),
        )

    @classmethod
    def from_group(cls, item: dict[str, str]) -> ModuleWork:
        testfiles = json.loads(item["testfiles"])
        if not isinstance(testfiles, list) or not all(isinstance(f, str) for f in testfiles):
            raise ValueError(f"testfiles of {item['module']} is not a JSON list of paths")
        part, parts = (int(n) for n in item.get("part", "1/1").split("/"))
        return cls(
            module=item["module"],
            testfiles=tuple(testfiles),
            ranges=item["ranges"],
            mutants=int(item["mutants"]),
            measured=float(item["seconds"]) if "seconds" in item else None,
            at_least=float(item["at_least"]) if "at_least" in item else None,
            scope=item.get("scope", ""),
            part=part,
            parts=parts,
            is_rest="rest" in item,
        )

    def to_group(self) -> dict[str, str]:
        group = {
            "module": self.module,
            "testfiles": _compact(list(self.testfiles)),
            "ranges": self.ranges,
            "mutants": str(self.mutants),
        }
        if self.measured is not None:
            group["seconds"] = str(self.measured)
        if self.at_least is not None:
            group["at_least"] = str(self.at_least)
        if self.part_label:
            group["scope"] = self.scope
            group["part"] = self.part_label
        if self.is_rest:
            group["rest"] = "yes"
        return group


@dataclass(frozen=True)
class Shard:
    pool: str
    work: tuple[ModuleWork, ...]

    @property
    def cost(self) -> float:
        return sum(w.cost for w in self.work)

    def matrix_entry(self, number: int, total: int) -> dict[str, str]:
        # A lone module names its own check; a packed shard says how many it
        # carries, so nothing looks dropped; a services shard says so.
        label = (
            self.work[0].label
            if len(self.work) == 1
            else f"shard {number}/{total} ({len(self.work)} modules)"
        )
        if self.pool == "services":
            label += " (services)"
        return {
            "label": label,
            "group": _compact([w.to_group() for w in self.work]),
            "pool": self.pool,
        }


@dataclass(frozen=True)
class ModuleRun:
    work: ModuleWork
    exit_code: int
    # Why the shard never started the module: its deadline left no room.
    not_started: str = ""
    seconds: float = 0.0
    # The cap the shard derived from the module's cost; None when the operator's cap ran it.
    derived_cap: int | None = None


@dataclass
class Outcome:
    """How one module's run ended: the record it writes and the exit code it returns."""

    status: Status
    reason: str = ""
    classified: list[tuple[str, str]] = field(default_factory=list)
    diffs: str = ""
    gap_lines: list[int] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return 0 if self.status in (Status.PASS, Status.SKIP) else 1


class UsageError(Exception):
    """A `module` invocation that cannot run; exits 2."""


class ExcludedModule(Exception):
    """A `module` invocation on a module the lane leaves out; exits 0 without mutating."""


def _compact(value: object) -> str:
    return json.dumps(value, separators=(",", ":"))


def _planned_group() -> str:
    """Return this shard's group from the plan file detect uploaded, empty when there is none."""
    plan, label = os.environ.get("MUTATION_PLAN"), os.environ.get("SHARD_LABEL")
    if not plan or not label:
        return ""
    try:
        groups = cast("dict[str, str]", json.loads(Path(plan).read_text()))
        return groups[label]
    except (OSError, ValueError, KeyError) as exc:
        raise UsageError(
            f"mutation shard could not read its plan {plan} for {label!r} ({exc!r})"
        ) from exc


def _say(*lines: str) -> None:
    for line in lines:
        print(line, file=sys.stderr, flush=True)


def isolated_children(requested: str | None, default: int) -> str:
    """Return the mutant child count, held to the Redis DBs the suite isolates a worker in.

    Past that many, worker k and k - DB_BLOCK_SIZE share a DB and one child's teardown
    flushes the other's keys.
    """
    spec = importlib.util.spec_from_file_location("redis_dbs", REPO_ROOT / REDIS_DBS_MODULE)
    assert spec is not None and spec.loader is not None
    redis_dbs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(redis_dbs)
    return str(min(int(requested or default), redis_dbs.DB_BLOCK_SIZE))


def mutant_workers() -> int:
    """Return every thread: a shard has its hosted runner to itself."""
    return os.cpu_count() or 2


def memory_available() -> int:
    """Return the bytes this process may use: its cgroup v2 limit when one is set, else RAM."""
    own = Path("/proc/self/cgroup").read_text().strip().removeprefix("0::/")
    limit_file = CGROUP_ROOT / own / "memory.max"
    if limit_file.is_file() and limit_file.read_text().strip() != "max":
        return int(limit_file.read_text())
    return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")


def memory_free() -> int:
    """Return the bytes a local run can take without pushing anything else out; RAM where unknown."""
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        found = re.search(r"^MemAvailable:\s+(\d+) kB$", meminfo.read_text(), re.MULTILINE)
        if found:
            return int(found[1]) * 1024
    return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")


def mutant_memory_cap(children: int) -> int:
    """Return the per-process data limit that keeps mutmut and every worker inside the share."""
    return int(memory_available() * MUTANT_MEMORY_SHARE / (children + 1))


def workdir_base() -> Path:
    """Return where module copies live: tmpfs when it has room, else apps/api."""
    explicit = os.environ.get("MUTMUT_WORKDIR_BASE")
    if explicit:
        return Path(explicit)
    if TMPFS.is_dir() and os.access(TMPFS, os.W_OK):
        if shutil.disk_usage(TMPFS).free > TMPFS_MIN_FREE_BYTES:
            return TMPFS
    return API_ROOT


def venv_python() -> Path:
    for candidate in (REPO_ROOT / ".venv/bin/python", API_ROOT / ".venv/bin/python"):
        if os.access(candidate, os.X_OK):
            return candidate
    raise SystemExit("ERROR: mutation.py — venv python not found (run nx run api:sync first).")


def verdict_root() -> Path:
    """Ask `verdict.py dir` where lane verdicts go; never derive it."""
    result = subprocess.run(
        [str(venv_python()), str(SCRIPT_DIR / "verdict.py"), "dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    resolved = result.stdout.strip()
    if result.returncode != 0 or not resolved:
        raise SystemExit(
            "ERROR: mutation.py — 'verdict.py dir' failed; cannot place the lane verdicts.\n"
            + result.stderr
        )
    return Path(resolved)


# ── matrix / plan ────────────────────────────────────────────────────────────


def _detector_output(paths: Sequence[str]) -> str:
    """Return what lib/mutation_matrix.py prints for these candidate module paths."""
    detector = subprocess.run(
        [sys.executable, str(LIB / "mutation_matrix.py")],
        input="".join(f"{p}\n" for p in paths),
        stdout=subprocess.PIPE,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    if detector.returncode < 0:
        raise SystemExit(f"mutation: the detector was killed by signal {-detector.returncode}")
    if detector.returncode != 0:
        # The detector has already said why on stderr.
        raise SystemExit(detector.returncode)
    return detector.stdout


def _parse_matrix(text: str) -> list[ModuleWork]:
    entries = json.loads(text)
    if not isinstance(entries, list):
        raise SystemExit("mutation matrix: the detector did not print a JSON list")
    return [ModuleWork.from_matrix(entry) for entry in entries]


def changed_matrix() -> str:
    """Return the matrix JSON for this diff: the detector's answer over its changed app modules."""
    changed = subprocess.run(
        [str(SCRIPT_DIR / "changes.sh"), "files", "py"],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
        cwd=REPO_ROOT,
    ).stdout.strip()
    if not changed:
        return "[]"
    if changed == "__FULL__":
        _say(
            "mutation matrix: push/full-scan event — skipping "
            "(diff-based check; already gated on the originating PR)"
        )
        return "[]"
    candidates = [path for path in changed.splitlines() if is_mutation_target(path)]
    return _detector_output(candidates).strip()


def is_mutation_target(path: str) -> bool:
    """Whether CI mutates this repo path: an app module, not an entry point or __init__."""
    return (
        path.startswith("apps/api/app/")
        and path.endswith(".py")
        and not path.endswith(("app/main.py", "app/worker.py", "__init__.py"))
    )


def cmd_matrix(_args: list[str]) -> int:
    print(changed_matrix())
    return 0


def _line_groups(
    mutant_lines: Sequence[tuple[int, int]], seconds_per_mutant: float, setup: float
) -> list[list[int]]:
    """Fill the changed lines, in order, into runs that each fit the shard budget.

    A line is never cut, so a line over the budget on its own is a run of its own. Every run
    pays `setup`, so one spends at least as long mutating as setting up.
    """
    capacity = max(
        max(SHARD_BUDGET_SECONDS - setup, setup) / seconds_per_mutant,
        # every closed run then holds over total / MAX_PARTS, so there are at most MAX_PARTS
        sum(n for _, n in mutant_lines) / MAX_PARTS + max(n for _, n in mutant_lines),
    )
    groups: list[list[int]] = [[]]
    filled = 0
    for line, n in sorted(mutant_lines):
        if groups[-1] and filled + n > capacity:
            groups.append([])
            filled = 0
        groups[-1].append(line)
        filled += n
    return groups


def _clip(ranges: Sequence[Sequence[int]], low: float, high: float) -> list[list[int]]:
    """Return the parts of `ranges` between line `low` and line `high`, both inclusive."""
    clipped = ([max(start, low), min(end, high)] for start, end in ranges)
    return [[int(start), int(end)] for start, end in clipped if start <= end]


def _share(seconds: float | None, mutants: int, total: int, setup: float) -> float | None:
    """Return a part's share of a module's seconds by mutants, the part paying the setup again."""
    if seconds is None:
        return None
    return setup + (seconds - setup) * mutants / total


def _parts(work: ModuleWork, groups: list[list[int]]) -> list[ModuleWork]:
    """Return one part per group of lines, each mutating the lines to mutate from the last part's end.

    A measured or bounded module's seconds are shared out by mutants.
    """
    ranges = json.loads(work.scope or work.ranges)
    bounds = [0, *(group[-1] for group in groups[:-1]), math.inf]
    parts = []
    for index, group in enumerate(groups):
        mutants = sum(n for line, n in work.mutant_lines if line in group)

        scope = _clip(ranges, bounds[index] + 1, bounds[index + 1])
        parts.append(
            dataclasses.replace(
                work,
                mutants=mutants,
                measured=_share(work.measured, mutants, work.mutants, work.setup_seconds),
                at_least=_share(work.at_least, mutants, work.mutants, work.setup_seconds),
                scope=_compact(scope),
                part=index + 1,
                parts=len(groups),
            )
        )
    return parts


def split(work: ModuleWork) -> list[ModuleWork]:
    """Cut a module over the shard budget into the fewest parts that each fit it.

    Each part mutates a contiguous run of the changed lines, so the parts' mutants are
    disjoint (mutmut keeps a mutant by the line it starts on) and together are the
    module's. A line is never cut, so a module may stay over the budget.
    """
    if work.cost <= SHARD_BUDGET_SECONDS or len(work.mutant_lines) < 2:
        return [work]
    seconds_per_mutant = (work.cost - work.setup_seconds) / work.mutants
    if seconds_per_mutant <= 0:
        return [work]
    return _parts(work, _line_groups(work.mutant_lines, seconds_per_mutant, work.setup_seconds))


def _spread(work: Sequence[ModuleWork], count: int) -> list[tuple[ModuleWork, ...]]:
    """Place the costliest module next onto the cheapest of `count` shards (LPT)."""
    packed: list[list[ModuleWork]] = [[] for _ in range(count)]
    loads = [0.0] * count
    for item in sorted(work, key=lambda w: w.cost, reverse=True):
        lightest = loads.index(min(loads))
        packed[lightest].append(item)
        loads[lightest] += item.cost
    return [tuple(group) for group in packed]


def _shards_to_fit(work: Sequence[ModuleWork]) -> int:
    """Return the fewest shards whose packing keeps each within SHARD_BUDGET_SECONDS.

    A module over the budget on its own takes a shard alone: no shard count can split it.
    """
    alone = sum(w.cost > SHARD_BUDGET_SECONDS for w in work)
    rest = sum(w.cost for w in work if w.cost <= SHARD_BUDGET_SECONDS)
    count = max(alone + math.ceil(rest / SHARD_BUDGET_SECONDS), 1)
    while count < len(work) and any(
        len(group) > 1 and sum(w.cost for w in group) > SHARD_BUDGET_SECONDS
        for group in _spread(work, count)
    ):
        count += 1
    return min(count, len(work))


def pack(modules: Sequence[ModuleWork]) -> list[Shard]:
    """Split modules into homogeneous shards that each fit the budget, balanced by cost.

    Each pool gets the fewest shards that fit SHARD_BUDGET_SECONDS: every shard
    pays a checkout, an install and a runner slot. A plan over MAX_SHARDS is cut
    back to it, each spare shard going to the pool with the most cost per shard.
    """
    members = {
        "services": [m for m in modules if m.needs_services],
        "unit": [m for m in modules if not m.needs_services],
    }
    live = {pool: members[pool] for pool in POOLS if members[pool]}
    totals = {pool: sum(w.cost for w in live[pool]) for pool in live}
    counts = {pool: _shards_to_fit(live[pool]) for pool in live}
    if sum(counts.values()) > MAX_SHARDS:
        counts = dict.fromkeys(live, 1)
        while sum(counts.values()) < MAX_SHARDS:
            hungry = [pool for pool in live if counts[pool] < len(live[pool])]
            counts[max(hungry, key=lambda pool: totals[pool] / counts[pool])] += 1
    return [
        Shard(pool, group)
        for pool in POOLS
        if pool in live
        for group in _spread(live[pool], counts[pool])
    ]


def _run_durations(run: Path) -> dict[str, float]:
    """Return the seconds one run measured per module, a split module's as if run whole.

    A split module counts only when the run measured every one of its parts: their sum,
    less the setup the extra parts paid.
    """
    durations: dict[str, float] = {}
    parts: dict[str, dict[int, float]] = {}
    totals: dict[str, int] = {}
    for path in sorted(run.glob(f"*/{DURATIONS_FILE}")):
        for label, seconds in json.loads(path.read_text()).items():
            match = _PART_LABEL.fullmatch(label)
            if match is None:
                durations[label] = float(seconds)
                continue
            module = match["module"]
            parts.setdefault(module, {})[int(match["part"])] = float(seconds)
            totals[module] = int(match["parts"])
    for module, measured in parts.items():
        if sorted(measured) == list(range(1, totals[module] + 1)):
            durations[module] = sum(measured.values()) - (len(measured) - 1) * (
                MODULE_OVERHEAD_SECONDS
            )
    return durations


def measured_durations(history: Path) -> dict[str, float]:
    """Read the seconds earlier runs measured per module; a newer run's measurement wins."""
    durations: dict[str, float] = {}
    if not history.is_dir():
        return durations
    runs = sorted((d for d in history.iterdir() if d.name.isdigit()), key=lambda d: -int(d.name))
    for run in runs:
        for module, seconds in _run_durations(run).items():
            durations.setdefault(module, seconds)
    return durations


def _run_floor_rates(run: Path) -> dict[str, float]:
    """Return the seconds per mutant each module took at least in one run: its slowest capped part's."""
    rates: dict[str, float] = {}
    for path in sorted(run.glob(f"*/*{LOWER_BOUNDS_SUFFIX}")):
        for label, bound in json.loads(path.read_text()).items():
            match = _PART_LABEL.fullmatch(label)
            module = label if match is None else match["module"]
            rate = (float(bound["seconds"]) - MODULE_OVERHEAD_SECONDS) / max(
                int(bound["mutants"]), 1
            )
            rates[module] = max(rates.get(module, 0.0), rate)
    return rates


def floor_rates(history: Path) -> dict[str, float]:
    """Read the per-mutant floor of each module the runs since its newest measurement were capped on."""
    floors: dict[str, float] = {}
    if not history.is_dir():
        return floors
    measured: set[str] = set()
    runs = sorted((d for d in history.iterdir() if d.name.isdigit()), key=lambda d: -int(d.name))
    for run in runs:
        for module, rate in _run_floor_rates(run).items():
            if module not in measured:
                floors[module] = max(floors.get(module, 0.0), rate)
        measured.update(_run_durations(run))
    return floors


@dataclass(frozen=True)
class LineProof:
    """Changed lines of one module that a run found clean, and what that says holds for.

    A mutant is made by the line it starts on and judged by the line that differs, in the changed
    lines of its day. So `lines` stay proven only for a diff whose changed lines are all in `judged`.
    """

    key: str
    judged: list[list[int]]
    lines: list[list[int]]

    @classmethod
    def of(cls, work: ModuleWork) -> LineProof:
        """Return what a clean run of this module, or of a piece of it, proves."""
        judged = json.loads(work.ranges)
        return cls(work.proof_key(), judged, json.loads(work.scope) if work.scope else judged)

    def holds_for(self, key: str, changed: set[int]) -> bool:
        return self.key == key and changed <= _lines_in(self.judged)


def _lines_in(ranges: Sequence[Sequence[int]]) -> set[int]:
    return {line for start, end in ranges for line in range(start, end + 1)}


def _ranges_over(lines: set[int]) -> list[list[int]]:
    """Return the fewest inclusive ranges that hold exactly these lines."""
    ranges: list[list[int]] = []
    for line in sorted(lines):
        if ranges and ranges[-1][1] == line - 1:
            ranges[-1][1] = line
        else:
            ranges.append([line, line])
    return ranges


def _write_proofs(path: Path, proofs: dict[str, list[LineProof]]) -> None:
    path.write_text(
        json.dumps(
            {module: [dataclasses.asdict(p) for p in found] for module, found in proofs.items()}
        )
    )


def line_proofs(history: Path) -> dict[str, list[LineProof]]:
    """Read every proof earlier runs recorded or carried forward, by module."""
    return _read_proofs(sorted(history.glob(f"*/*/*{PROOFS_SUFFIX}")))


def _read_proofs(paths: Sequence[Path]) -> dict[str, list[LineProof]]:
    found: dict[str, list[LineProof]] = {}
    for path in paths:
        for module, recorded in json.loads(path.read_text()).items():
            # A run from before lines were kept wrote one hash a module, which matches none now.
            if not isinstance(recorded, list):
                continue
            known = found.setdefault(module, [])
            for proof in (LineProof(**fields) for fields in recorded):
                # Each run carries the proofs of the runs before it: kept once, or they multiply.
                if proof not in known:
                    known.append(proof)
    return found


def batch_runs(repo: str) -> list[str]:
    """Return the ids of the newest completed ci.yml runs on this repo's merge-queue batch branches."""
    return _completed_runs(
        repo, "event=push", lambda branch: branch.startswith(QUEUE_BRANCH_PREFIX)
    )


def manual_runs(repo: str, branch: str) -> list[str]:
    """Return the ids of the newest completed manual ci.yml runs of one branch of this repo."""
    query = f"event={MANUAL_EVENT}&branch={urllib.parse.quote(branch, safe='')}"
    return _completed_runs(repo, query, branch.__eq__)


def _completed_runs(repo: str, query: str, wanted: Callable[[str], bool]) -> list[str]:
    listing = GitHub.from_env().get(
        f"repos/{repo}/actions/workflows/ci.yml/runs?{query}&status=completed&per_page=100"
    )
    runs = []
    for run in records(listing, "workflow_runs"):
        head_repo = run.get("head_repository")
        branch = run.get("head_branch")
        # A fork's run could upload any proofs it liked: same-repo branches only.
        if not (isinstance(branch, str) and wanted(branch)):
            continue
        if not (isinstance(head_repo, dict) and head_repo.get("full_name") == repo):
            continue
        if run.get("conclusion") in UNMEASURED_CONCLUSIONS:
            continue
        runs.append(str(field_of(run, "id", int)))
    return runs[:HISTORY_RUNS]


def cmd_history(_args: list[str]) -> int:
    """Land the durations and proofs earlier runs uploaded, one directory per run id.

    The newest batch runs', and on a manual run its own branch's earlier manual runs' too, so
    a second one mutates only what changed. The queue never trusts a manual run's proof.
    """
    out = Path(os.environ["MUTATION_HISTORY_DIR"])
    out.mkdir(parents=True, exist_ok=True)
    repo = os.environ["GITHUB_REPOSITORY"]
    try:
        earlier = batch_runs(repo)
        if os.environ.get("GITHUB_EVENT_NAME") == MANUAL_EVENT:
            earlier += manual_runs(repo, os.environ["GITHUB_REF_NAME"])
    except GitHubError as err:
        print(
            f"::warning::mutation history: the earlier runs are unreadable ({err}); "
            "the plan uses the estimates"
        )
        return 0

    def download(run: str) -> None:
        # No such artifact (a run that mutated nothing) is not an error: the next run may have it.
        subprocess.run(
            ["gh", "run", "download", run, "--repo", repo, "-p", f"{DURATIONS_ARTIFACT}-*"]
            + ["-D", str(out / run)],
            capture_output=True,
            check=False,
        )

    # Every job waits for this one, so the runs download side by side: 17 s one after another.
    with ThreadPoolExecutor(max_workers=2 * HISTORY_RUNS) as pool:
        list(pool.map(download, earlier))
    measured = measured_durations(out)
    print(
        f"mutation history: {len(measured)} module(s) measured across {len(earlier)} earlier run(s)"
    )
    return 0


def _without(work: ModuleWork, proven: set[int]) -> ModuleWork | None:
    """Return the module with only its unproven changed lines to mutate; None when none is left."""
    left = _lines_in(json.loads(work.ranges)) - proven
    if not left:
        return None
    mutant_lines = tuple((line, count) for line, count in work.mutant_lines if line in left)
    mutants = sum(count for _, count in mutant_lines)
    total = max(work.mutants, 1)
    return dataclasses.replace(
        work,
        scope=_compact(_ranges_over(left)),
        mutants=mutants,
        mutant_lines=mutant_lines,
        measured=_share(work.measured, mutants, total, work.setup_seconds),
        at_least=_share(work.at_least, mutants, total, work.setup_seconds),
        is_rest=True,
    )


def unproven(modules: list[ModuleWork], recorded: dict[str, list[LineProof]]) -> list[ModuleWork]:
    """Take away the changed lines earlier runs proved clean, and the modules with none left."""
    reused: dict[str, list[LineProof]] = {}
    left: list[ModuleWork] = []
    told: list[str] = []
    for work in modules:
        if work.module not in recorded:
            left.append(work)
            continue
        changed, key = _lines_in(json.loads(work.ranges)), work.proof_key()
        held = [proof for proof in recorded[work.module] if proof.holds_for(key, changed)]
        if not held:
            left.append(work)
            continue
        reused[work.module] = held
        proven = set().union(*(_lines_in(proof.lines) for proof in held))
        rest = _without(work, proven)
        if rest is not None:
            left.append(rest)
        told.append(
            f"  {work.module}: {len(changed - proven)} of {len(changed)} changed lines left"
        )
    carried = os.environ.get("MUTATION_PROOFS_OUT")
    if carried:
        # Re-published by this run, so a proof never ages out of the HISTORY_RUNS window.
        _write_proofs(Path(carried), reused)
    if told:
        print(
            f"{len(told)} module(s) with lines already proven clean by an earlier run, with the "
            "module, its tests and this tool unchanged since — not mutated again:"
        )
        print("\n".join(sorted(told)))
    return left


def cmd_plan(_args: list[str]) -> int:
    history = os.environ.get("MUTATION_HISTORY_DIR")
    measured = measured_durations(Path(history)) if history else {}
    floors = floor_rates(Path(history)) if history else {}
    changed = [
        dataclasses.replace(
            work,
            measured=measured.get(work.module),
            at_least=(
                MODULE_OVERHEAD_SECONDS + floors[work.module] * work.mutants
                if work.module in floors
                else None
            ),
        )
        for work in _parse_matrix(changed_matrix())
    ]
    modules = unproven(changed, line_proofs(Path(history)) if history else {})
    entries = [part for work in modules for part in split(work)]
    for work in entries:
        if work.part == 1 and work.parts > 1:
            print(
                f"{work.module} is estimated over the {SHARD_BUDGET_SECONDS}s shard budget — split "
                f"into {work.parts} parts by changed line; it passes only if every part does"
            )
    shards = pack(entries)
    include = [shard.matrix_entry(n, len(shards)) for n, shard in enumerate(shards, start=1)]
    # The label alone is the matrix value, so the job row reads `mutation
    # (<label>)`; the job looks its pool up in shard_defs and its group in the plan file,
    # an artifact because a split module's groups outgrew the 1 MB of job outputs.
    shard_defs = {entry["label"]: {"pool": entry["pool"]} for entry in include}
    plan_out = os.environ.get("MUTATION_PLAN_OUT")
    if plan_out:
        Path(plan_out).write_text(_compact({entry["label"]: entry["group"] for entry in include}))
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a") as handle:
            handle.write(f"shards={_compact([entry['label'] for entry in include])}\n")
            handle.write(f"shard_defs={_compact(shard_defs)}\n")
            handle.write(f"count={len(include)}\n")
    if len(shards) < len(entries):
        waves = math.ceil(len(shards) / MUTATION_WAVE)
        print(
            f"{len(entries)} module(s) or part(s) packed into {len(shards)} shards by estimated "
            f"cost ({waves} wave(s) of {MUTATION_WAVE})"
        )
    else:
        print(f"{len(entries)} module(s) or part(s) to mutate, one shard each")
    for entry, shard in zip(include, shards, strict=True):
        known = sum(work.measured is not None for work in shard.work)
        print(
            f"  [{entry['pool']:8}] ~{int(shard.cost):>5}s  {entry['label']} "
            f"({known} of {len(shard.work)} measured)"
        )
        if shard.cost > SHARD_BUDGET_SECONDS:
            print(
                f"::warning::mutation plan: {entry['label']} is estimated at {int(shard.cost)}s, "
                f"over the {SHARD_BUDGET_SECONDS}s shard budget — the shard stops starting "
                f"modules at {SHARD_DEADLINE_SECONDS}s and reports the rest as timed out"
            )
    return 0


# ── shard ────────────────────────────────────────────────────────────────────


def parse_group(raw: str) -> list[ModuleWork]:
    entries = json.loads(raw)
    if not isinstance(entries, list) or not entries:
        raise ValueError("group is empty")
    return [ModuleWork.from_group(entry) for entry in entries]


def unreachable_service() -> str | None:
    """Return why the contract tier's services cannot be reached, or None when both answer."""
    for name, fallback in (("POSTGRES_URL", 5432), ("REDIS_URL", 6379)):
        url = os.environ.get(name, "")
        if not url:
            return f"{name} is unset — nothing published this lane service endpoints"
        parsed = urlparse(url)
        host, port = parsed.hostname or "localhost", parsed.port or fallback
        try:
            socket.create_connection((host, port), timeout=5).close()
        except OSError as exc:
            return f"{name} at {host}:{port} is unreachable: {exc}"
    return None


def services_precondition(work: Sequence[ModuleWork]) -> str | None:
    """Return why this shard must not run, or None; drops an inherited flag a unit shard must not see.

    A contract test without services SKIPS, so its mutants read as uncovered
    (a false green); USE_REAL_SERVICES on a unit shard swaps the unit tier's
    fakes for real clients, so every mutant dies of a connection error.
    """
    if any(w.needs_services for w in work):
        if os.environ.get("USE_REAL_SERVICES") != "1":
            return (
                f"this shard maps {SERVICES_TIER} tests but USE_REAL_SERVICES is not 1 — every "
                "contract test would skip and its mutants would be reported as uncovered rather "
                "than surviving. On CI the job must run with pool=services "
                "(setup-python-test-env); locally, run it as `mise mutation:one <module>`, which "
                "starts this machine's test-services lane and points the run at it."
            )
        problem = unreachable_service()
        if problem:
            print(problem, file=sys.stderr)
            return (
                f"this shard maps {SERVICES_TIER} tests and USE_REAL_SERVICES=1, but the services "
                "are not reachable — the contract tests would ERROR on connect, and an erroring "
                "test kills every mutant it touches (a green shard that proved nothing)."
            )
    elif os.environ.pop("USE_REAL_SERVICES", None) == "1":
        print(
            f"mutation shard: no {SERVICES_TIER} tests in this shard — unsetting "
            "USE_REAL_SERVICES so the unit tiers keep their mocked services"
        )
    return None


@contextmanager
def shard_base() -> Generator[Path | None]:
    """Stage ONE real copy of app/ + tests/ + scripts/ that every module hardlinks."""
    base = workdir_base() / f".mutation-base-{os.getpid()}"
    shutil.rmtree(base, ignore_errors=True)
    staged: Path | None = base
    try:
        base.mkdir(parents=True)
        for tree in ("app", "tests", "scripts"):
            shutil.copytree(API_ROOT / tree, base / tree, symlinks=True)
        for name in ("pyproject.toml", "pytest.ini"):
            shutil.copy2(API_ROOT / name, base / name)
    except OSError as exc:
        print(
            f"::warning::mutation shard could not stage its base copy in {base} ({exc}) "
            "— each module will copy for itself"
        )
        shutil.rmtree(base, ignore_errors=True)
        staged = None
    try:
        yield staged
    finally:
        if staged is not None:
            shutil.rmtree(staged, ignore_errors=True)


def module_cap(work: ModuleWork, seconds_left: float) -> int | None:
    """Return mutmut's cap for this module given the shard's remaining time; None to not start it."""
    cap = min(work.mutmut_cap, int(seconds_left - MODULE_WRAPUP_SECONDS))
    return cap if cap >= MIN_MODULE_CAP_SECONDS else None


def cap_override() -> int | None:
    """Return the operator's MUTMUT_CAP_SECONDS, which replaces every derived cap; None when unset."""
    raw = os.environ.get(MUTMUT_CAP_ENV)
    if raw is None:
        return None
    if not raw.isdigit() or int(raw) == 0:
        raise UsageError(
            f"{MUTMUT_CAP_ENV}={raw!r} is not a positive whole number of seconds — unset it to "
            "derive each module's cap from its cost, or set it to give every module that cap"
        )
    return int(raw)


def run_module(
    work: ModuleWork, log_path: Path, env: dict[str, str], deadline: float, cap: int | None
) -> ModuleRun:
    """Run `module` for one entry as its own process group, under a cap that ends by the deadline.

    A given cap is the operator's and is used as is; None derives it from the module's cost.
    """
    derived = cap is None
    if cap is None:
        cap = module_cap(work, deadline - time.monotonic())
    if cap is None:
        reason = (
            f"not started: the shard reached its {SHARD_DEADLINE_SECONDS}s deadline first "
            f"(this module was estimated at {int(work.cost)}s) — nothing was proven here"
        )
        print(f"::error::mutation for {work.label} {reason}")
        return ModuleRun(work, MUTMUT_TIMED_OUT, not_started=reason)
    part = [work.scope, work.part_label] if work.part_label else []
    with log_path.open("a") as log:
        # mutation_report reads the marker line back, so the estimate goes on its own line.
        log.write(
            f"=== {work.module} ===\n"
            f"{f'part {work.part_label}, ' if part else ''}"
            f"estimated {int(work.cost)}s, mutmut cap {cap}s\n"
        )
        log.flush()
        started = time.monotonic()
        proc = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "module",
                work.module,
                _compact(list(work.testfiles)),
                work.ranges or "[]",
                *part,
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            env={**env, MUTMUT_CAP_ENV: str(cap)},
            cwd=REPO_ROOT,
            start_new_session=True,
        )
        try:
            rc = proc.wait(timeout=cap + MODULE_WRAPUP_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            rc = KILLED_BY_CAP
    seconds = round(time.monotonic() - started, 1)
    if rc in report.TIMEOUT_EXIT_CODES:
        print(
            f"::error::mutation for {work.label} exceeded its timeout and was killed "
            "— see the log for the last phase reached"
        )
    return ModuleRun(work, rc, seconds=seconds, derived_cap=cap if derived else None)


def _without_log_suffix(path: Path) -> str:
    text = str(path)
    return text.removesuffix(".log")


def _run_verdict(run: ModuleRun, record_dir: Path) -> report.ModuleVerdict:
    """Return a run's verdict: its record, else why it has none."""
    work = run.work
    if run.not_started:
        return report.ModuleVerdict(
            module=work.module,
            status=Status.TIMED_OUT.value,
            path=f"apps/api/{work.module}",
            reason=run.not_started,
            part=work.part_label,
        )
    record = record_dir / report.record_name(work.module, work.part_label)
    if record.exists():
        return report.from_dict(json.loads(record.read_text()))
    return report.missing_record_verdict(work.module, run.exit_code, "apps/api", work.part_label)


def write_history(
    runs: Sequence[ModuleRun],
    verdicts: Sequence[report.ModuleVerdict],
    durations: Path,
) -> None:
    """Record what the next plan reads: run seconds, capped runs' floors, and the lines proved clean.

    Only a run that graded its mutants measured the module, and only a run of all its changed
    lines measured the whole of it. A run stopped at its own cap took at least that cap; an error,
    the operator's cap or a run never started says nothing. Only a pass proves its lines.
    """
    pairs = list(zip(runs, verdicts, strict=True))
    durations.write_text(
        json.dumps(
            {
                run.work.label: run.seconds
                for run, v in pairs
                if v.status in GRADED and not run.work.is_rest
            }
        )
    )
    Path(str(durations).removesuffix(report.DURATIONS_SUFFIX) + LOWER_BOUNDS_SUFFIX).write_text(
        json.dumps(
            {
                run.work.label: {"seconds": run.derived_cap, "mutants": run.work.mutants}
                for run, v in pairs
                if v.status == Status.TIMED_OUT and run.derived_cap is not None
            }
        )
    )
    proofs: dict[str, list[LineProof]] = {}
    for run, verdict in pairs:
        if verdict.status == Status.PASS:
            proofs.setdefault(run.work.module, []).append(LineProof.of(run.work))
    _write_proofs(
        Path(str(durations).removesuffix(report.DURATIONS_SUFFIX) + PROOFS_SUFFIX), proofs
    )


def cmd_shard(_args: list[str]) -> int:
    # The step's clock starts with this process, CPU-slot wait included.
    started = time.monotonic()
    os.chdir(REPO_ROOT)
    try:
        cap = cap_override()
        raw = os.environ.get("GROUP") or _planned_group()
    except UsageError as exc:
        print(f"::error::{exc}")
        return 2
    if not raw:
        print("::error::mutation shard started with no GROUP — the plan job did not emit one")
        return 1
    try:
        work = parse_group(raw)
    except (ValueError, KeyError, TypeError) as exc:
        print(
            "::error::mutation shard could not read its GROUP — the plan job emitted "
            f"something unusable ({exc})"
        )
        return 1
    problem = services_precondition(work)
    if problem:
        print(f"::error::{problem}")
        return 1
    # An operator's cap replaces the CI step's budget: every module gets all of it.
    deadline = started + (
        SHARD_DEADLINE_SECONDS if cap is None else len(work) * (cap + MODULE_WRAPUP_SECONDS)
    )

    log_path = Path(os.environ.get("SHARD_LOG") or "shard.log").resolve()
    log_path.write_text("")
    # Both names derive from SHARD_LOG: `local` runs one shard per module in
    # one directory, and fixed names would overwrite each other's record.
    shard_verdict = Path(_without_log_suffix(log_path) + ".verdict.json")
    shard_durations = Path(_without_log_suffix(log_path) + report.DURATIONS_SUFFIX)
    record_dir = Path(_without_log_suffix(log_path) + ".records")
    shutil.rmtree(record_dir, ignore_errors=True)
    record_dir.mkdir(parents=True)

    children = isolated_children(os.environ.get("MUTMUT_MAX_CHILDREN"), mutant_workers())
    print(f"mutation shard: {children} mutant worker(s)", flush=True)
    env = {
        **os.environ,
        "MUTMUT_MAX_CHILDREN": children,
        "MUTATION_VERDICT_DIR": str(record_dir),
        "GAIA_REPO_ROOT": str(REPO_ROOT),
    }
    with shard_base() as base:
        if base is not None:
            env["MUTMUT_SHARD_BASE"] = str(base)
        runs = [run_module(entry, log_path, env, deadline, cap) for entry in work]

    # tail, never the whole file: a busy shard log is 13MB, and feeding that
    # through the runner's live-log pipe is where this step used to freeze.
    print(f"--- {log_path.name} (last 200KB; full file in the artifact) ---")
    with log_path.open("rb") as handle:
        handle.seek(max(log_path.stat().st_size - SHARD_LOG_TAIL_BYTES, 0))
        sys.stdout.write(handle.read().decode("utf-8", "replace"))
    sys.stdout.flush()

    verdicts = [_run_verdict(run, record_dir) for run in runs]
    report.report_shard(
        verdicts, repo_root=REPO_ROOT, verdict_out=verdict_root(), out=shard_verdict
    )
    shutil.rmtree(record_dir)
    write_history(runs, verdicts, shard_durations)

    failed = [run for run in runs if run.exit_code != 0]
    if not failed:
        print("Mutation shard OK — every module clean")
        return 0
    names = ", ".join(run.work.label for run in failed)
    shard_lane = os.environ.get("SHARD_LANE")
    if shard_lane:
        # The shard's own row: its modules' verdicts carry the findings.
        subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / report.VERDICT_SCRIPT),
                "emit",
                "--lane",
                shard_lane,
                "--status",
                "fail",
                "--summary",
                f"{len(failed)} of {len(runs)} module(s) did not pass: {names}",
                "--out",
                str(verdict_root()),
            ],
            check=True,
        )
    print(f"::error::mutation failed for: {names}")
    return failed[-1].exit_code


# ── local ────────────────────────────────────────────────────────────────────


def _local_status(work: ModuleWork, rc: int, log_dir: Path) -> str:
    """Read one local shard's outcome off its replay record and exit code, never its log."""
    if rc == 0:
        return "pass"
    record = log_dir / f"{work.module.replace('/', '_')}.verdict.json"
    if record.exists():
        modules = json.loads(record.read_text()).get("modules", [])
        if modules and modules[0].get("status") in (Status.SURVIVORS, Status.GAP):
            return "survivors"
    return "error"


def _repo_paths(args: list[str]) -> list[str]:
    """Spell each module the way the diff does, whether given as app/... or apps/api/app/..."""
    return [f"apps/api/{a.removeprefix('apps/api/')}" for a in args]


def cmd_local(args: list[str]) -> int:
    os.chdir(REPO_ROOT)
    try:
        cap = cap_override()
    except UsageError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if cap is not None:
        print(f"mutation: {MUTMUT_CAP_ENV}={cap} — every module gets {cap}s, no shard deadline")
    refused = [p for p in _repo_paths(args) if not is_mutation_target(p)]
    if refused:
        print(
            f"ERROR: not a mutation target: {' '.join(refused)}. CI only mutates modules under "
            "apps/api/app/ (not app/main.py, app/worker.py or __init__.py), so there is "
            "nothing to run for these; cover them with a test instead.",
            file=sys.stderr,
        )
        return 2
    os.nice(LOCAL_NICENESS)
    LOCAL_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCAL_LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(
                f"ERROR: another `mutation.py local` run is using {LOCAL_LOG_DIR}/ in this "
                "checkout; wait for it, or pass every module to one run.",
                file=sys.stderr,
            )
            return 2
        return _run_local(args)


def local_lanes(modules: list[ModuleWork], services_lanes: int = 1) -> list[list[ModuleWork]]:
    """Split modules into lanes that run side by side, the services lanes first.

    Services modules are dealt over at most services_lanes lanes, each later given its own
    xdist worker id (local_services_worker): the test-services databases, Redis DB and vhost
    are keyed on it, so lanes never empty each other's rows mid-test. A services lane runs its
    modules one after another, so they start first.
    """
    services = [m for m in modules if m.needs_services]
    count = min(max(services_lanes, 1), len(services))
    shared = [services[i::count] for i in range(count)]
    return shared + [[m] for m in modules if not m.needs_services]


def local_services_children(services_lanes: int, workers: int) -> int:
    """Return how many mutant children each services lane may run, every one on its own worker id."""
    return max(min(workers, LOCAL_SERVICES_WORKERS // services_lanes), 1)


def local_services_worker(lane_index: int, children: int) -> str:
    """Return the first worker id of services lane lane_index; its mutant children count up from it.

    gw0 stays with the unit lanes, which share it as they always have.
    """
    return f"gw{1 + lane_index * children}"


def local_parallelism(lanes: int, budget: int, ram_bytes: int) -> tuple[int, int]:
    """Return how many lanes run at once and how many mutant workers each gets.

    Modules x workers split one CPU budget. A module spends most of its run on serial startup
    (copy, clean run, stats), so many lanes of two workers finish a wide diff far sooner than a
    few lanes of many; a lone lane still takes the whole budget. Each lane holds about
    LOCAL_LANE_MEMORY_BYTES, so RAM caps the lane count too.
    """
    by_cpu = max(budget // LOCAL_WORKERS_PER_LANE, 1)
    by_memory = max(ram_bytes // LOCAL_LANE_MEMORY_BYTES, 1)
    jobs = max(min(lanes, by_cpu, by_memory), 1)
    return jobs, max(budget // jobs, 1)


def local_proofs() -> Path:
    return local_store.shared_store(REPO_ROOT, "gaia-mutation-local")


def remember_clean(store: Path, work: ModuleWork, key: str) -> None:
    """Record that a module came back clean, unless it or its tests were edited while it ran."""
    proof = LineProof.of(work)
    if proof.key != key:
        return
    store.mkdir(exist_ok=True)
    name = hashlib.sha256(_compact([work.module, dataclasses.asdict(proof)]).encode()).hexdigest()
    _write_proofs(store / f"{name}{PROOFS_SUFFIX}", {work.module: [proof]})
    local_store.forget_old(store)


def _with_services(args: list[str]) -> None:
    """Start over as a command of this machine's test-services lane, which exports the endpoints."""
    sys.stdout.flush()
    services = [str(SCRIPT_DIR / "test-services.sh"), "exec", "--"]
    os.execvp("bash", ["bash", *services, sys.executable, str(SCRIPT_DIR / "mutation.py"), *args])


def run_batch(batch: list[ModuleWork], number: int, children: str) -> dict[str, str]:
    """Mutate the modules in one process; return the status of each one it could judge.

    Each verdict lands where a shard of that module alone would leave it.
    """
    log = LOCAL_LOG_DIR / f"batch-{number}.log"
    records = LOCAL_LOG_DIR / f"batch-{number}.records"
    records.mkdir()
    with log.open("w") as out:
        subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "batch"],
            env={
                **os.environ,
                "GROUP": _compact([work.to_group() for work in batch]),
                "MUTATION_VERDICT_DIR": str(records.resolve()),
                "MUTMUT_MAX_CHILDREN": children,
                MUTMUT_CAP_ENV: str(
                    cap_override()
                    or max(sum(w.mutmut_cap for w in batch), MUTMUT_CAP_FLOOR_SECONDS)
                ),
            },
            stdout=out,
            stderr=subprocess.STDOUT,
            check=False,
        )
    judged: dict[str, str] = {}
    for work in batch:
        record = records / report.record_name(work.module, "")
        if not record.exists():
            continue
        verdict = report.from_dict(json.loads(record.read_text()))
        report.write_record_set(
            LOCAL_LOG_DIR / f"{work.module.replace('/', '_')}.verdict.json", [verdict]
        )
        judged[work.module] = (
            "pass" if verdict.status in (Status.PASS, Status.SKIP) else "survivors"
        )
    return judged


def run_batches(
    modules: list[ModuleWork], children: str
) -> tuple[list[tuple[ModuleWork, str]], list[ModuleWork]]:
    """Batch the modules, unit and services apart; return the judged ones and those that need their own run."""
    outcomes: list[tuple[ModuleWork, str]] = []
    alone: list[ModuleWork] = []
    pools = ([m for m in modules if not m.needs_services], [m for m in modules if m.needs_services])
    batches = [
        pool[i : i + LOCAL_BATCH_MODULES]
        for pool in pools
        for i in range(0, len(pool), LOCAL_BATCH_MODULES)
    ]
    for number, batch in enumerate(batches, start=1):
        keys = {work.module: work.proof_key() for work in batch}
        started = time.monotonic()
        judged = run_batch(batch, number, children)
        print(
            f"mutation: batch {number}/{len(batches)}: {len(judged)} of {len(batch)} module(s) "
            f"judged in {int(time.monotonic() - started)}s",
            flush=True,
        )
        for work in batch:
            status = judged.get(work.module)
            if status is None:
                alone.append(work)
                continue
            if status == "pass":
                remember_clean(local_proofs(), work, keys[work.module])
            print(f"  {'pass     ' if status == 'pass' else 'SURVIVORS'} {work.module}", flush=True)
            outcomes.append((work, status))
    return outcomes, alone


def run_alone(alone: list[ModuleWork], budget: int) -> list[tuple[ModuleWork, str]]:
    """Give each module a shard of its own, side by side within the CPU budget and the free memory."""
    lanes = local_lanes(alone, min(budget // LOCAL_WORKERS_PER_LANE, LOCAL_MAX_SERVICES_LANES))
    jobs, workers = local_parallelism(len(lanes), budget, memory_free())
    jobs = int(os.environ.get("MUTATION_JOBS") or jobs)
    children = isolated_children(os.environ.get("MUTMUT_MAX_CHILDREN"), workers)
    services_lanes = sum(lane[0].needs_services for lane in lanes)
    services_children = local_services_children(max(services_lanes, 1), int(children))
    print(
        f"mutation: {len(alone)} module(s) on their own — budget {budget} vCPUs, "
        f"{jobs} in parallel x {children} mutant worker(s)",
        flush=True,
    )

    def run_one(work: ModuleWork, lane_env: dict[str, str]) -> tuple[ModuleWork, str]:
        slug = work.module.replace("/", "_")
        output = LOCAL_LOG_DIR / f"{slug}.out"
        key = work.proof_key()
        started = time.monotonic()
        with output.open("w") as out:
            rc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "shard"],
                env={
                    **os.environ,
                    "GROUP": _compact([work.to_group()]),
                    "SHARD_LOG": str(LOCAL_LOG_DIR / f"{slug}.log"),
                    "MUTMUT_MAX_CHILDREN": children,
                    **lane_env,
                },
                stdout=out,
                stderr=subprocess.STDOUT,
                check=False,
            ).returncode
        seconds = int(time.monotonic() - started)
        status = _local_status(work, rc, LOCAL_LOG_DIR)
        if status == "pass":
            remember_clean(local_proofs(), work, key)
        log = LOCAL_LOG_DIR / f"{slug}.log"
        line = {
            "pass": f"  pass      {work.module}  ({seconds}s)",
            "survivors": f"  SURVIVORS {work.module}  ({seconds}s, {log})",
            # A refused shard never writes its log; the reason is in its output.
            "error": f"  ERROR     {work.module}  (run produced no result; {output})",
        }[status]
        if status == "error":
            reasons = [r for r in output.read_text().splitlines() if r.startswith("::error::")]
            line = "\n".join([line, *(f"            {reason}" for reason in reasons)])
        print(line, flush=True)
        return work, status

    def run_lane(index: int, lane: list[ModuleWork]) -> list[tuple[ModuleWork, str]]:
        lane_env = (
            {
                "PYTEST_XDIST_WORKER": local_services_worker(index, services_children),
                "MUTMUT_MAX_CHILDREN": str(services_children),
            }
            if lane[0].needs_services
            else {}
        )
        return [run_one(work, lane_env) for work in lane]

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return [
            outcome for lane in pool.map(run_lane, range(len(lanes)), lanes) for outcome in lane
        ]


def report_local(outcomes: list[tuple[ModuleWork, str]]) -> int:
    """Name what failed, with each survivor's view, and return the run's exit code."""
    errored = [w.module for w, status in outcomes if status == "error"]
    failed = [w.module for w, status in outcomes if status == "survivors"]
    if errored:
        print("\nmutation: module(s) produced NO result (crash or timeout, not survivors):")
        for module in errored:
            print(f"  {module}")
        print("  Retry these with MUTATION_JOBS=1 before believing anything about them.")
    if failed:
        print("\nmutation: module(s) with survivors on changed lines:", flush=True)
        for module in failed:
            record = LOCAL_LOG_DIR / f"{module.replace('/', '_')}.verdict.json"
            subprocess.run(
                [sys.executable, str(LIB / "mutation_report.py"), "survivors", str(record)],
                check=False,
            )
    if errored or failed:
        return 1
    print(f"mutation: all {len(outcomes)} module(s) clean")
    return 0


def _run_local(args: list[str]) -> int:
    shutil.rmtree(LOCAL_LOG_DIR, ignore_errors=True)
    LOCAL_LOG_DIR.mkdir(parents=True)
    # Cleared once, and only this lane's subtree: a stale module from an earlier
    # local run would otherwise consolidate as a lane of this one.
    shutil.rmtree(verdict_root() / "mutation", ignore_errors=True)

    if args:
        modules = _parse_matrix(_detector_output(_repo_paths(args)))
    else:
        store = local_proofs()
        proofs = _read_proofs(sorted(store.glob(f"*{PROOFS_SUFFIX}")))
        modules = unproven(_parse_matrix(changed_matrix()), proofs)
    if not modules:
        print("mutation: nothing left to mutate on the changed app modules")
        return 0
    if os.environ.get("USE_REAL_SERVICES") != "1" and any(m.needs_services for m in modules):
        _with_services(["local", *args])
    print(f"mutation: {len(modules)} module(s), logs in {LOCAL_LOG_DIR}/")

    nproc = os.cpu_count() or 2
    budget = int(os.environ.get("MUTATION_CPU_BUDGET") or (nproc - 2 if nproc > 3 else 1))
    outcomes, alone = run_batches(
        modules, isolated_children(os.environ.get("MUTMUT_MAX_CHILDREN"), budget)
    )
    if alone:
        outcomes += run_alone(alone, budget)
    return report_local(outcomes)


# ── module ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ModuleRequest:
    module: str
    testfiles: tuple[str, ...]
    # The PR's changed lines, which survivors are judged against.
    ranges: str
    # The changed lines this run mutates: all of ranges, or one part's slice of them.
    scope: str
    # "i/k" when this run is part i of a module split into k, else "".
    part: str = ""
    # Whether its nearest tests already killed mutants of the lines no longer in scope.
    has_kills: bool = False

    @classmethod
    def from_args(cls, args: list[str]) -> ModuleRequest:
        if not args:
            raise UsageError(
                "usage: mutation.py module <module> [test-file] [ranges] [scope part] "
                "(e.g. app/services/foo.py)"
            )
        module = args[0].removeprefix("apps/api/")
        if not module.startswith("app/"):
            raise UsageError("module must be under app/ (e.g. app/services/foo.py)")
        rel = Path(module.removeprefix("app/"))
        testfile_arg = (
            args[1] if len(args) > 1 and args[1] else f"tests/unit/{rel.parent}/test_{rel.stem}.py"
        )
        # Omitted ranges are derived by the same code the lane uses, so a local
        # run scopes identically instead of to a scope that cannot fail.
        ranges = args[2] if len(args) > 2 else ""
        if not ranges:
            derived = subprocess.run(
                [sys.executable, str(LIB / "mutation_matrix.py"), "--scope", module],
                stdout=subprocess.PIPE,
                text=True,
                check=False,
                cwd=REPO_ROOT,
            )
            if derived.returncode != 0:
                # The detector has already said why on stderr.
                raise SystemExit(1)
            ranges = derived.stdout.strip()
            if ranges == EXCLUDED_SCOPE:
                raise ExcludedModule(module)
        if ranges in ("", "[]"):
            raise UsageError(
                f"mutation: empty line scope for {module} — refusing to run.\n"
                "  An empty scope classifies every survivor as out-of-scope and exits 0,\n"
                "  which reports a pass it did not earn. Pass explicit ranges as argument 3,\n"
                "  or let them be derived (omit it) from the diff against the base branch."
            )
        testfiles = _testfiles(testfile_arg)
        for testfile in testfiles:
            if not (API_ROOT / testfile).is_file():
                raise UsageError(
                    f"test file not found: {testfile} — pass it explicitly as the second argument."
                )
        scope, part = _part_args(args[3:]) or (ranges, "")
        return cls(module, testfiles, ranges, scope, part)


def _part_args(args: list[str]) -> tuple[str, str] | None:
    """Read arguments 4 and 5, a part's line scope and its i/k; None for a whole module."""
    if not args:
        return None
    if len(args) != 2:
        raise UsageError("arguments 4 and 5 come together: a part's line scope and its i/k")
    scope, part = args
    if scope in ("", "[]") or not re.fullmatch(r"[1-9]\d*/[1-9]\d*", part):
        raise UsageError(
            f"a part needs a non-empty line scope and an i/k label, got {scope!r} {part!r}"
        )
    return scope, part


def _testfiles(arg: str) -> tuple[str, ...]:
    """Read argument 2: ONE path as a human types it, or the lane's compact JSON array."""
    if not arg.startswith("["):
        return (arg,)
    try:
        files = json.loads(arg)
    except json.JSONDecodeError as exc:
        raise UsageError(f"argument 2 starts with '[' but is not valid JSON: {exc}") from exc
    if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
        raise UsageError("argument 2 must be a JSON array of path strings")
    if not files:
        raise UsageError("argument 2 is an empty JSON array — no test file to run")
    return tuple(cast("list[str]", files))


class Phases:
    """Print a breadcrumb per phase, so a run killed at its cap says where it hung."""

    def __init__(self) -> None:
        self.start = time.monotonic()

    def __call__(self, name: str) -> None:
        _say(f"[phase +{int(time.monotonic() - self.start)}s] {name}")


def copy_workdir(requests: Sequence[ModuleRequest], workdir: Path) -> None:
    """Give the run a private tree: hardlinks of the shard's base, or a real copy.

    Never symlinks: one inode under two sys.path entries makes CPython refuse
    to load the module twice. The files this run WRITES are real copies.
    """
    shutil.rmtree(workdir, ignore_errors=True)
    base = os.environ.get("MUTMUT_SHARD_BASE")
    if base and Path(base).is_dir():
        try:
            shutil.copytree(base, workdir, symlinks=True, copy_function=os.link)
        except OSError:
            shutil.rmtree(workdir, ignore_errors=True)
        else:
            for private in ("pyproject.toml", *(request.module for request in requests)):
                (workdir / private).unlink()
                shutil.copy2(API_ROOT / private, workdir / private)
            return
    workdir.mkdir(parents=True)
    for tree in ("app", "tests", "scripts"):
        shutil.copytree(API_ROOT / tree, workdir / tree, symlinks=True)
    # pytest.ini carries asyncio_mode=auto; under /dev/shm nothing above has it.
    for name in ("pyproject.toml", "pytest.ini"):
        shutil.copy2(API_ROOT / name, workdir / name)


def _mapped_tests(requests: Sequence[ModuleRequest]) -> list[str]:
    return list(dict.fromkeys(test for request in requests for test in request.testfiles))


def configure_mutmut(requests: Sequence[ModuleRequest], workdir: Path) -> None:
    """Scope mutmut 3.x to these modules and their tests — it scopes only through config."""
    selection = ", ".join(map(json.dumps, _mapped_tests(requests)))
    sources = ", ".join(json.dumps(request.module) for request in requests)
    replacement = (
        "[tool.mutmut]\n"
        f"source_paths = [{sources}]\n"
        'also_copy = ["app", "tests", "scripts", "pytest.ini"]\n'
        # 20, not 8: a deeper call chain silently unlinked tests from mutants.
        "max_stack_depth = 20\n"
        'do_not_mutate_patterns = ["# pragma: no mutate"]\n'
        "debug = true\n"
        f"pytest_add_cli_args_test_selection = [{selection}]\n"
        # Explicit plugin list paired with PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 skips
        # importlib.metadata pytest11 scanning on every forked mutant child (~150-400ms/mutant).
        'pytest_add_cli_args = ["-p", "asyncio", "-p", "timeout", "-p", "pytest_mock", '
        '"-p", "hypothesis.extra.pytestplugin", "-p", "respx.plugin", "-p", "time_machine", '
        '"-p", "anyio.pytest_plugin", "-p", "pytest_check", '
        '"-p", "mutmut_in_test_marker", "-p", "mutmut_worker_slot", '
        '"-o", "timeout_func_only=true", "-o", '
        f"'addopts={PLUGIN_FENCE} --timeout={MUTANT_TEST_TIMEOUT}']\n"
    )
    pyproject = workdir / "pyproject.toml"
    # The only [tool.mutmut] there is: written here, never read from the checkout.
    text = re.sub(r"(?ms)^\[tool\.mutmut\].*?(?=^\[|\Z)", "", pyproject.read_text())
    pyproject.write_text(f"{text.rstrip()}\n\n{replacement}")


def mutmut_cap_seconds() -> int:
    """Return the cap the shard (or an operator) gave this module; a bare `module` run gets the floor."""
    cap = cap_override()
    return MUTMUT_CAP_FLOOR_SECONDS if cap is None else cap


def _tee(source: IO[bytes], log: IO[bytes]) -> None:
    for chunk in iter(source.readline, b""):
        log.write(chunk)
        log.flush()
        sys.stderr.buffer.write(chunk)
        sys.stderr.buffer.flush()


def run_mutmut(
    requests: Sequence[ModuleRequest], venv: Path, workdir: Path, deadline: float
) -> tuple[int, str]:
    """Run mutmut in its own session until `deadline` (monotonic), teed into mutmut.log."""
    children = isolated_children(os.environ.get("MUTMUT_MAX_CHILDREN"), mutant_workers())
    (workdir / WORKER_SLOT_DIR).mkdir()
    env = {
        **os.environ,
        **SINGLE_THREADED_NATIVE_POOLS,
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "MUTMUT_MAX_CHILDREN": children,
        "MUTMUT_SCOPES": _compact({r.module: json.loads(r.scope) for r in requests}),
        "MUTMUT_MAPPED_TESTS": _compact({r.module: r.testfiles for r in requests}),
        IN_TEST_DIR_ENV: str(workdir / IN_TEST_DIR),
        WORKER_SLOT_DIR_ENV: str(workdir / WORKER_SLOT_DIR),
        "PYTHONPATH": str(REPO_ROOT / "scripts" / "test")
        + os.pathsep
        + os.environ.get("PYTHONPATH", ""),
    }
    # The patches load first: decorated functions become targets, generation is
    # scoped to the changed lines, the also_copy tree is hardlinked, and only the
    # tests that reach a mutant are run again. The C-extension-heavy imports happen
    # before the stats pass can unload them.
    run_args = ["run", "--max-children", children]
    child_code = (
        "import mutmut_decorated_patch; "
        "import mutmut_diff_scope; "
        "import mutmut_hardlink_copy; "
        "import mutmut_covering_tests; "
        "import sys as _sys; "
        f"_sys.argv += {run_args!r}; "
        "from mutmut.__main__ import cli; cli()"
    )
    (workdir / IN_TEST_DIR).mkdir()
    log_path = workdir / "mutmut.log"
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            [str(venv), "-c", child_code],
            cwd=workdir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        if sys.platform == "linux":
            # Before the stats run allocates; every forked mutant inherits it.
            cap = mutant_memory_cap(int(children))
            resource.prlimit(proc.pid, resource.RLIMIT_DATA, (cap, cap))
        assert proc.stdout is not None
        tee = threading.Thread(target=_tee, args=(proc.stdout, log), daemon=True)
        tee.start()
        try:
            rc = proc.wait(timeout=max(deadline - time.monotonic(), 0))
        except subprocess.TimeoutExpired:
            rc = MUTMUT_TIMED_OUT
        finally:
            # Reap the detached session on EVERY path: a straggler there survives
            # the step abort, which walks only the step's own process tree.
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            tee.join()
    return rc, log_path.read_text(errors="replace")


def _pytest_passes(
    venv: Path, cwd: Path, testfiles: Sequence[str], extra: Sequence[str], log: Path
) -> bool:
    with log.open("w") as out:
        return (
            subprocess.run(
                [str(venv), "-m", "pytest", "-q", *testfiles, *extra, "-o", PLAIN_RUN_ADDOPTS],
                cwd=cwd,
                stdout=out,
                stderr=subprocess.STDOUT,
                check=False,
            ).returncode
            == 0
        )


def diagnose(log: str) -> RunFailure | None:
    return next((failure for failure in RunFailure if failure.value in log), None)


def uncovered_outcome(request: ModuleRequest, venv: Path, workdir: Path) -> Outcome:
    """Judge a module none of whose mutants a mapped test reaches."""
    module = request.module
    # "No covering test" is two facts: nothing mutatable on the changed lines
    # (silence is right), or executable lines no test reaches (the gap).
    # mutmut resolves [tool.mutmut] from the cwd, and only the workdir copy has it.
    # Only the lines this run mutated: another part's lines are that part's to judge.
    gap = subprocess.run(
        [str(venv), str(LIB / "mutation_gap.py"), str(API_ROOT / module), request.scope],
        cwd=workdir,
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    ).stdout
    gap_lines = [int(token) for token in gap.split()]
    if gap_lines:
        _say(
            f"MUTATION FAILED — changed code no test reaches in {module}:",
            f"      line(s) {' '.join(map(str, gap_lines))}",
            "      These are executable lines inside a function that this PR added or",
            "      changed, and none of the module's mapped tests execute them, so no",
            "      mutant there could ever be killed. Write a test that runs them and",
            "      asserts what they do — or, if they are only reachable through the",
            "      contract tier, say so: that tier does not run in this lane.",
        )
        return Outcome(Status.GAP, gap_lines=gap_lines)
    return _skip(
        f"SKIP: {module} — nothing on the changed lines for a test to pin (imports, "
        "constants, docstrings, decorators, or code inside a decorated function, which "
        "mutmut 3.7 cannot mutate)."
    )


def failed_run_outcome(
    request: ModuleRequest, venv: Path, workdir: Path, log: str
) -> Outcome | None:
    """Judge a mutmut run that exited non-zero; None when its results are still worth reading."""
    module = request.module
    failure = diagnose(log)
    if failure is None:
        return no_state_outcome(module, workdir, log)
    if failure is RunFailure.NO_COVERING_TEST:
        return uncovered_outcome(request, venv, workdir)
    if failure is RunFailure.CLEAN_RUN_FAILED:
        # Module-level state can leak across mutmut's one-process phases: the
        # tests passing in the plain copy is what says it is mutmut, not them.
        plain = workdir / "plain-check.log"
        if _pytest_passes(
            venv, workdir, request.testfiles, ("-p", "no:randomly", "-p", "no:random-order"), plain
        ):
            return _skip(
                f"SKIP: {module} — the tests pass in the plain copy but fail under mutmut's "
                "single-process phase transitions (module-level state does not survive "
                "stats->clean->mutants in one process, a documented mutmut 3.7 limitation)."
            )
        return _error(f"REAL FAILURE: {module}'s tests fail in the plain copy too — see {plain}")
    if failure is RunFailure.BAD_TEST_COMMAND:
        mutants = workdir / "mutants"
        check = workdir / "mutants-tree-check.log"
        extra = ("--rootdir=.", "-p", "no:randomly", "-p", "no:random-order", "-p", "no:xdist")
        if mutants.is_dir() and _pytest_passes(venv, mutants, request.testfiles, extra, check):
            return _skip(
                f"SKIP: {module} — the same pytest run passes on mutmut's instrumented tree out "
                "of process, but fails inside mutmut's in-process stats tracer (import-time work "
                "in the module trips it, a documented mutmut 3.7 limitation)."
            )
        return _error(
            f"REAL FAILURE: mutmut could not run {' '.join(request.testfiles)} (pytest "
            f"usage/collection error), and the run also fails on the instrumented tree — see {check}"
        )
    return _skip(
        f"SKIP: {module} — mutmut cannot collect stats for a module that invokes its own "
        "function at import time (the trampoline resolves the calling frame, which during "
        "import is <frozen importlib._bootstrap>)."
    )


def no_state_outcome(module: str, workdir: Path, log: str) -> Outcome | None:
    """Return the error of a failed run that left no mutmut state; None when it left some."""
    if (workdir / "mutants" / "mutmut-stats.json").exists():
        # A non-zero exit AFTER the mutants ran (the loguru teardown crash) leaves
        # the results as the source of truth; an incomplete run fails there.
        return None
    # `mise ci:remote` keys on this exact line in the shard log artifact.
    _say("MUTATION RUN FAILED (no state produced) — see mutmut's output above.")
    timed_out = len(_TIMED_OUT_TEST.findall(log))
    if timed_out:
        return Outcome(
            Status.ERROR,
            f"{module} reached no verdict: {timed_out} test(s) hit the {MUTANT_TEST_TIMEOUT}s "
            "per-test timeout before mutmut graded a mutant, so no survivors were measured",
        )
    if fault := report.runner_fault(log):
        if beside := report.failures_beside_runner_fault(log):
            return Outcome(
                Status.ERROR,
                f"{module} reached no verdict: {len(beside)} test(s) fail on the unmutated code "
                f"(first: {beside[0]}) beside a runner fault ({fault}); fix that test, "
                "not a survivor",
            )
        return Outcome(
            Status.ERROR,
            f"{module} reached no verdict: a runner fault ({fault}) broke the clean run "
            "before mutmut graded a mutant, not a failing assertion; re-run once, and if it "
            "repeats the tests are leaking that resource",
        )
    if failed := _FAILED_TEST.findall(log):
        return Outcome(
            Status.ERROR,
            f"{module} reached no verdict: {len(failed)} test(s) fail on the unmutated code, "
            f"so mutmut graded no mutant (first: {failed[0]}); fix that test, not a survivor",
        )
    return Outcome(
        Status.ERROR,
        f"{module} reached no verdict: mutmut produced no state and no test hit the "
        f"{MUTANT_TEST_TIMEOUT}s per-test timeout, so no mutant was graded and no survivors "
        "were measured — see shard.log",
    )


def _skip(reason: str) -> Outcome:
    _say(reason)
    return Outcome(Status.SKIP, reason)


def _error(reason: str) -> Outcome:
    _say(reason)
    return Outcome(Status.ERROR, reason)


def read_results(venv: Path, workdir: Path) -> list[tuple[str, str]] | Outcome:
    """Return every mutant with mutmut's status, or the error outcome of an unreadable read.

    Only lines naming a mutant count: a banner mutmut prints there is not one.
    """
    result = subprocess.run(
        [str(venv), "-m", "mutmut", "results", "--all", "True"],
        cwd=workdir,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return _error(f"MUTATION RESULTS UNREADABLE — 'mutmut results' failed:\n{result.stderr}")
    return [
        (match["name"], match["status"])
        for match in map(_RESULT_LINE.match, result.stdout.splitlines())
        if match
    ]


def killed_in_test(workdir: Path) -> dict[str, str]:
    """Map each mutant whose child was killed inside a test body to that test's node id."""
    return {marker.name: marker.read_text() for marker in (workdir / IN_TEST_DIR).iterdir()}


def classify(
    venv: Path, name: str, status: str, request: ModuleRequest, workdir: Path
) -> str | None:
    """Return the classifier's verdict for one mutant, or None when it gave none we know."""
    line = f"    {name}: {status}"
    verdict = subprocess.run(
        [
            str(venv),
            str(REPO_ROOT / "scripts/test/mutation_classify.py"),
            line,
            str(workdir),
            request.ranges,
            request.module,
        ],
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    ).stdout.strip()
    kind = verdict.partition(":")[0]
    if kind not in CLASSIFIER_KINDS or (kind != "EQUIV" and ":" not in verdict):
        _say(
            f"MUTATION CLASSIFIER FAILED on: {line}",
            f"  verdict='{verdict}' — a survivor with no verdict must not vanish from every bucket.",
        )
        return None
    return verdict


def _incomplete_run(module: str, workdir: Path, counts: Counter[str], total: int) -> Outcome | None:
    """Return the verdict of a run that did not grade every mutant, or None when it did."""
    if total == 0:
        if not (workdir / "mutmut.log").stat().st_size and not (workdir / "mutants").is_dir():
            # No results, an empty log and no mutants/ tree: the child never ran,
            # which is not the zero-mutant skip below, where mutmut said so.
            _say(
                "MUTATION RUN PRODUCED NO RESULTS — the mutmut child did not run.",
                f"  Nothing was mutated and nothing was proven about {module}.",
            )
            return Outcome(Status.ERROR, "mutmut produced no results — the child did not run")
        return _skip(f"mutmut generated no mutants on the changed lines of {module}")
    if counts["not checked"]:
        return _error(
            f"MUTATION RUN INCOMPLETE — {counts['not checked']} mutant(s) were never checked; "
            "the run was interrupted."
        )
    unbucketed = sum(n for status, n in counts.items() if status not in COUNTED_STATUSES)
    if unbucketed or (counts["segfault"] and not crashes_count_as_detected(counts)):
        return _error(
            f"MUTATION RUN INCOMPLETE — {counts['segfault']} segfault(s) and {unbucketed} "
            f"unbucketed mutant(s) of {total} reached NO verdict (on macOS see the NO_PROXY "
            "note in tests/conftest.py)."
        )
    return None


def crashes_count_as_detected(counts: Counter[str]) -> bool:
    """Say whether a crashed mutant counts as caught: on Linux, beside real verdicts.

    Under the memory cap a runaway mutant can die as a segfault instead of MemoryError; the
    suite failed, so it is detected, like a timeout. Off Linux a segfault is the fork crash,
    and a module where nothing but crashes came back proves nothing either way.
    """
    return sys.platform == "linux" and bool(counts["killed"] or counts["survived"])


def _crash_note(counts: Counter[str]) -> str:
    return (
        f"{counts['segfault']} mutant(s) crashed their test process (segfault) — counted as "
        "detected, like a timeout"
    )


def _ungraded_outcome(
    request: ModuleRequest, workdir: Path, counts: Counter[str], total: int
) -> Outcome:
    """Judge a run where no mutant was killed or survived: a timeout, or nothing."""
    module = request.module
    in_test = killed_in_test(workdir)
    if in_test:
        mutant, test = min(in_test.items())
        return _error(
            f"MUTATION TIMED OUT — {len(in_test)} of {total} mutant(s) of {module} were "
            f"killed inside a test body (first: {mutant} in {test}) and not one was killed "
            "or survived: the mutants hang the tests, so no survivors were measured."
        )
    return _error(
        f"MUTATION PROVED NOTHING — all {total} mutant(s) of {module} ran and not one was "
        f"killed or survived ({counts['suspicious']} suspicious, {counts['no tests']} no "
        "tests): fix the run or pick a test file that exercises the module."
    )


def _classified(
    request: ModuleRequest, venv: Path, workdir: Path, results: list[tuple[str, str]], status: str
) -> list[tuple[str, str]] | Outcome:
    """Classify every mutant with this mutmut status; an ERROR outcome if one gets no verdict."""
    names = [name for name, mutant_status in results if mutant_status == status]
    # Each verdict is its own process, and nothing else of this module runs beside them.
    children = int(isolated_children(os.environ.get("MUTMUT_MAX_CHILDREN"), mutant_workers()))
    with ThreadPoolExecutor(max_workers=children) as pool:
        verdicts = list(
            pool.map(lambda name: classify(venv, name, status, request, workdir), names)
        )
    classified: list[tuple[str, str]] = []
    for name, verdict in zip(names, verdicts, strict=True):
        if verdict is None:
            return Outcome(Status.ERROR, f"the survivor classifier gave no verdict for {name}")
        classified.append((name, verdict))
    return classified


def _survivor_diffs(venv: Path, workdir: Path, names: list[str]) -> str:
    """Return `mutmut show` for each real survivor, concatenated."""
    diffs = ""
    for name in names:
        shown = subprocess.run(
            [str(venv), "-m", "mutmut", "show", name],
            cwd=workdir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
        if shown.returncode != 0:
            _say(f"  (diff of {name} unavailable)")
        diffs += shown.stdout
    return diffs


def graded_outcome(
    request: ModuleRequest,
    venv: Path,
    workdir: Path,
    phase: Phases,
    results: list[tuple[str, str]],
) -> Outcome:
    """Judge a module from mutmut's results on it: complete, graded, and what survived where."""
    counts = Counter(status for _name, status in results)
    total = len(results)
    incomplete = _incomplete_run(request.module, workdir, counts, total)
    if incomplete is not None:
        return incomplete
    if counts["suspicious"]:
        _say(
            f"NOTE: {counts['suspicious']} of {total} mutant(s) came back 'suspicious' — the test "
            "process exited in none of the ways mutmut reads, so they prove NOTHING either way."
        )
    if not counts["killed"] and not counts["survived"]:
        return _ungraded_outcome(request, workdir, counts, total)
    crashed = _crash_note(counts) if counts["segfault"] else ""
    if crashed:
        _say(f"NOTE: {crashed}.")

    phase("classify survivors")
    classified = _classified(request, venv, workdir, results, "survived")
    if isinstance(classified, Outcome):
        return classified
    no_tests = _classified(request, venv, workdir, results, "no tests")
    if isinstance(no_tests, Outcome):
        return no_tests
    uncovered_changed = [name for name, verdict in no_tests if verdict.startswith("CHANGED:")]
    _notes(classified, uncovered_changed, counts["no tests"])

    real = [name for name, verdict in classified if verdict.startswith("CHANGED:")]
    diffs = ""
    if real:
        phase("collect survivor diffs")
        diffs = _survivor_diffs(venv, workdir, real)
        _say(diffs)
    return Outcome(
        Status.SURVIVORS if real else Status.PASS,
        reason=crashed,
        classified=classified,
        diffs=diffs,
    )


def _notes(classified: list[tuple[str, str]], uncovered_changed: list[str], no_tests: int) -> None:
    """Print every exclusion before the verdict, so none is invisible on a failing run."""
    if uncovered_changed:
        _say(
            f"NOTE: {len(uncovered_changed)} mutant(s) ON CHANGED LINES have NO covering test —",
            "      a coverage hole wearing a clean result:",
            *(f"  {name}" for name in uncovered_changed),
        )
    if no_tests:
        _say(f"NOTE: {no_tests} mutant(s) had no covering test across the WHOLE module.")
    for kind, note in (
        ("UNCHANGED", "survivor(s) on lines the PR did not touch (diff-driven gate):"),
        ("EQUIV", "provably equivalent mutant(s) (see scripts/test/mutation_classify.py):"),
        (
            "LOGGING",
            "mutant(s) excluded as logging-only (inside a wide-event log call):",
        ),
        ("LINTED", "mutant(s) excluded as lint-caught (the tool-dump-boundary lint, #917):"),
    ):
        names = [name for name, verdict in classified if verdict.partition(":")[0] == kind]
        if names:
            _say(f"NOTE: {len(names)} {note}", *(f"  {name}" for name in names))


def mutate(request: ModuleRequest, venv: Path, workdir: Path) -> Outcome:
    # The cap runs from module launch, as run_module's kill does: that kill cannot
    # reach mutmut's own session, so preparation must not push mutmut past it.
    deadline = time.monotonic() + mutmut_cap_seconds()
    phase = Phases()
    phase("copy workdir")
    copy_workdir([request], workdir)
    configure_mutmut([request], workdir)
    phase("mutmut run")
    _say(f"mutating {request.module} (tests: {' '.join(request.testfiles)}) ...")
    rc, log = run_mutmut([request], venv, workdir, deadline)
    if rc == MUTMUT_TIMED_OUT:
        return Outcome(
            Status.TIMED_OUT,
            f"mutmut ran past its {mutmut_cap_seconds()}s cap for {request.module} and was "
            "stopped — nothing was proven here",
        )
    if rc != 0:
        judged = failed_run_outcome(request, venv, workdir, log)
        if judged is not None:
            return judged
    phase("collect results")
    results = read_results(venv, workdir)
    if isinstance(results, Outcome):
        return results
    return graded_outcome(request, venv, workdir, phase, results)


def broken_on_unmutated_code(log: str) -> set[str]:
    """Name the test files that failed before mutmut reached its first mutant."""
    if MUTANTS_STARTED in log:
        return set()
    return {test.partition("::")[0] for test in _FAILED_TEST.findall(log)}


def judge_in_batch(
    request: ModuleRequest,
    venv: Path,
    workdir: Path,
    phase: Phases,
    results: list[tuple[str, str]],
) -> Outcome | None:
    """Return a module's verdict from the batch's results, or None when only a run of its own can say."""
    own = _own_results(request, results)
    if all(status == "no tests" for _name, status in own):
        # A module with some mutants killed and some untested passes with a note, as in the lane.
        if request.has_kills:
            return Outcome(Status.PASS)
        return uncovered_outcome(request, venv, workdir)
    outcome = graded_outcome(request, venv, workdir, phase, own)
    return outcome if outcome.status in (Status.PASS, Status.SURVIVORS) else None


def nearest_tests(request: ModuleRequest) -> tuple[str, ...]:
    """Return the mapped test files named after the module: the likeliest to kill its mutants."""
    name = Path(request.module).stem.removesuffix("s")
    return tuple(test for test in request.testfiles if name in Path(test).name)


def _spans(source: str) -> dict[str, list[tuple[int, int]]]:
    """Return the lines of each function mutmut mutates, by the name it gives the function's mutants."""
    spans: dict[str, list[tuple[int, int]]] = {}
    for node in ast.parse(source).body:
        for inner in node.body if isinstance(node, ast.ClassDef) else [node]:
            if isinstance(inner, ast.FunctionDef | ast.AsyncFunctionDef):
                owner = f"ǁ{node.name}ǁ" if isinstance(node, ast.ClassDef) else "_"
                spans.setdefault(f"x{owner}{inner.name}", []).append(
                    (inner.lineno, inner.end_lineno or inner.lineno)
                )
    return spans


def unkilled(request: ModuleRequest, results: list[tuple[str, str]]) -> ModuleRequest | None:
    """Return the module with only the functions still to judge, or None when every mutant was killed.

    A test that kills a mutant settles it whichever other tests are mapped. Whole functions, since
    a mutant is made by the line it starts on and reported on the line that differs. A changed line
    in no function that had a mutant killed is still to judge.
    """
    scope = _lines_in(json.loads(request.scope))
    statuses: dict[str, set[str]] = {}
    for name, status in results:
        statuses.setdefault(name.rpartition(".")[2].partition("__mutmut_")[0], set()).add(status)
    settled = {
        line
        for function, spans in _spans((API_ROOT / request.module).read_text()).items()
        if statuses.get(function) == {"killed"}
        for start, end in spans
        for line in range(start, end + 1)
    }
    left = scope - settled
    # Lines outside every function have no mutant: alone they are nothing to run again for.
    if statuses and all(seen == {"killed"} for seen in statuses.values()):
        return None
    return dataclasses.replace(
        request,
        scope=_compact(_ranges_over(left)),
        has_kills=any("killed" in seen for seen in statuses.values()),
    )


def settle_nearest(
    requests: list[ModuleRequest], venv: Path, workdir: Path, record_dir: Path
) -> list[ModuleRequest]:
    """Mutate each module against its nearest tests alone; return what the full set must still judge.

    The mapped tests are every file that imports the module: for eight database modules 2,792
    tests, of which 277 were in files named after one and killed nearly every mutant.
    """
    near = {
        request.module: dataclasses.replace(request, testfiles=tests)
        for request in requests
        if (tests := nearest_tests(request)) and len(tests) < len(request.testfiles)
    }
    if not near:
        return requests
    phase = Phases()
    phase(f"nearest tests of {len(near)} modules")
    results = batch_results(list(near.values()), venv, workdir)
    if not isinstance(results, list):
        return requests
    left: list[ModuleRequest] = []
    for request in requests:
        own = _own_results(request, results)
        rest = unkilled(request, own) if request.module in near else request
        if rest is None:
            _record(request, Outcome(Status.PASS), record_dir)
        else:
            left.append(rest)
    return left


def _own_results(request: ModuleRequest, results: list[tuple[str, str]]) -> list[tuple[str, str]]:
    dotted = request.module.removesuffix(".py").replace("/", ".")
    return [(name, status) for name, status in results if name.rpartition(".")[0] == dotted]


def batch_results(
    requests: list[ModuleRequest], venv: Path, workdir: Path
) -> list[tuple[str, str]] | set[str]:
    """Mutate the modules in one process; return every mutant's status, or the test files that broke it.

    An empty set is a run that failed for a reason no test file explains.
    """
    copy_workdir(requests, workdir)
    configure_mutmut(requests, workdir)
    _rc, log = run_mutmut(requests, venv, workdir, time.monotonic() + mutmut_cap_seconds())
    if broken := broken_on_unmutated_code(log):
        return broken
    if diagnose(log) is not RunFailure.NO_COVERING_TEST and MUTANTS_STARTED not in log:
        return set()
    results = read_results(venv, workdir)
    return set() if isinstance(results, Outcome) else results


def mutate_batch(
    requests: list[ModuleRequest], venv: Path, workdir: Path, record_dir: Path
) -> list[ModuleRequest]:
    """Mutate the modules in one process and record each verdict; return the modules worth another try.

    A test that fails on the unmutated code stops mutmut for every module, so the modules it is
    mapped to are left to runs of their own and the rest are returned.
    """
    phase = Phases()
    phase(f"all mapped tests of {len(requests)} modules")
    results = batch_results(requests, venv, workdir)
    if isinstance(results, set):
        if results:
            _say(f"not batched, their tests fail before any mutant: {' '.join(sorted(results))}")
        return [r for r in requests if results and not results.intersection(r.testfiles)]
    for request in requests:
        outcome = judge_in_batch(request, venv, workdir, phase, results)
        if outcome is not None:
            _record(request, outcome, record_dir)
    return []


def _record(request: ModuleRequest, outcome: Outcome, directory: Path) -> None:
    verdict = report.add_classified(
        report.ModuleVerdict(
            module=request.module,
            status=outcome.status.value,
            path=f"apps/api/{request.module}",
            testfiles=list(request.testfiles),
            gap_lines=list(outcome.gap_lines),
            reason=outcome.reason or None,
            part=request.part,
        ),
        API_ROOT / request.module,
        outcome.classified,
        outcome.diffs,
    )
    report.write_record(directory / report.record_name(request.module, request.part), verdict)
    if verdict.survivors:
        print(report.render_report(verdict), flush=True)


def _terminate(signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)


@contextmanager
def private_workdir() -> Generator[Path]:
    """Name this process's scratch tree, and take it away however the run ends."""
    os.environ["MUTMUT_MAX_CHILDREN"] = isolated_children(
        os.environ.get("MUTMUT_MAX_CHILDREN"), mutant_workers()
    )
    workdir = workdir_base() / f".mutation-{os.getpid()}"
    signal.signal(signal.SIGTERM, _terminate)
    signal.signal(signal.SIGINT, _terminate)
    try:
        yield workdir
    finally:
        if not os.environ.get("MUTMUT_KEEP_WORKDIR"):
            shutil.rmtree(workdir, ignore_errors=True)


def cmd_batch(_args: list[str]) -> int:
    os.chdir(REPO_ROOT)
    work = parse_group(os.environ["GROUP"])
    problem = services_precondition(work)
    if problem:
        _say(problem)
        return 1
    requests = [ModuleRequest(w.module, w.testfiles, w.ranges, w.scope or w.ranges) for w in work]
    record_dir = Path(os.environ["MUTATION_VERDICT_DIR"])
    with private_workdir() as workdir:
        requests = settle_nearest(requests, venv_python(), workdir, record_dir)
        while requests:
            requests = mutate_batch(requests, venv_python(), workdir, record_dir)
    return 0


def cmd_module(args: list[str]) -> int:
    record_dir = os.environ.get("MUTATION_VERDICT_DIR")
    try:
        request = ModuleRequest.from_args(args)
        cap_override()
    except ExcludedModule:
        return 0
    except UsageError as exc:
        _say(str(exc))
        module = args[0].removeprefix("apps/api/") if args else ""
        if record_dir and module.startswith("app/"):
            part = args[4] if len(args) == 5 else ""
            unrunnable = ModuleRequest(module, testfiles=(), ranges="", scope="", part=part)
            _record(unrunnable, Outcome(Status.ERROR, str(exc).splitlines()[0]), Path(record_dir))
        return 2
    with private_workdir() as workdir:
        outcome = mutate(request, venv_python(), workdir)
        _record(request, outcome, Path(record_dir) if record_dir else workdir)
    if outcome.status is Status.PASS:
        print(f"Mutation: OK — no survivors on changed lines in {request.module}")
    return outcome.exit_code


# ── survivors / replay ───────────────────────────────────────────────────────


def cmd_survivors(args: list[str]) -> int:
    """Print every surviving mutant from a shard artifact, diffs included."""
    if not args or not args[0]:
        print(
            "usage: mutation.py survivors <verdict.json|record-dir|shard.log> [--json]",
            file=sys.stderr,
        )
        return 2
    return subprocess.run(
        [
            sys.executable,
            str(LIB / "mutation_report.py"),
            "survivors",
            *args,
            "--api-prefix",
            "apps/api",
        ],
        check=False,
    ).returncode


def cmd_replay(args: list[str]) -> int:
    """Reproduce ONE survivor from its recorded diff on a scratch copy of apps/api."""
    if len(args) < 2 or not args[0] or not args[1]:
        print(
            "usage: mutation.py replay <verdict.json|shard.log> <mutant-id|file.py:LINE>",
            file=sys.stderr,
        )
        return 2
    venv = venv_python()
    return subprocess.run(
        [
            str(venv),
            str(LIB / "mutation_report.py"),
            "replay",
            args[0],
            args[1],
            "--repo-root",
            str(REPO_ROOT),
            "--api-root",
            str(API_ROOT),
            "--python",
            str(venv),
        ],
        check=False,
    ).returncode


COMMANDS: dict[str, Callable[[list[str]], int]] = {
    "matrix": cmd_matrix,
    "history": cmd_history,
    "plan": cmd_plan,
    "shard": cmd_shard,
    "module": cmd_module,
    "batch": cmd_batch,
    "local": cmd_local,
    "survivors": cmd_survivors,
    "replay": cmd_replay,
}


def main(argv: list[str]) -> int:
    handler = COMMANDS.get(argv[0] if argv else "")
    if handler is None:
        print(f"mutation.py: unknown subcommand '{argv[0] if argv else ''}'", file=sys.stderr)
        print(__doc__, file=sys.stderr)
        return 2
    # Mutants run from a copy of apps/api outside the repo, so code that reads
    # a repo-root file (scripts/ci/analytics.py) is told where the repo is.
    os.environ["GAIA_REPO_ROOT"] = str(REPO_ROOT)
    return handler(argv[1:])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
