"""The test-python slices lib/test-slices.json defines: who owns a test file, and each run's plan.

`python3 -m lib.test_slices history` (pytest.sh timings) downloads what recent merge queue
runs recorded per test file. Without it (pytest.sh slices) each pool's files are packed into
its slices by the newest of those, and the matrices are printed for ci.yml.

Env: TEST_TIMINGS_DIR, GITHUB_REPOSITORY and GH_TOKEN to read the timings; CI_TIER;
ONLY_CHECKS (lib/only_checks.py) to plan only the slices those checks name.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from typing import cast

from lib import only_checks
from lib.github import GitHub, GitHubError, field_of, records

SLICES_FILE = Path(__file__).with_name("test-slices.json")
API_DIR = Path(__file__).resolve().parents[3] / "apps" / "api"
# pytest.ini's python_files.
TEST_FILE_GLOB = "test_*.py"
# Slices of one pool exchange tests, so they must set up the same things.
POOL_NEEDS = (
    "services",
    "services_only",
    "chromium",
    "models",
    "packages",
    "serial",
    "contexts",
    "engines",
)
TIMINGS_PREFIX = "test-timings-"
# Only queue batches: a verified master push runs no test, so it never records timings.
QUEUE_BRANCH_PREFIX = "gitea-mq/"
# A batch that skipped the tests recorded none, so more than one is downloaded.
HISTORY_RUNS = 4

Definition = dict[str, str]


class PlanError(Exception):
    """A plan that would skip a test file or run one twice."""


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


@dataclass(frozen=True)
class Slice:
    """One slice: its paths and --ignore flags together say what it runs (paths relative to apps/api)."""

    name: str
    paths: tuple[str, ...]
    ignore: tuple[str, ...]
    services: bool

    def owns(self, path: str) -> bool:
        return any(_under(path, p) for p in self.paths) and not any(
            _under(path, i) for i in self.ignore
        )


def definitions(slices_file: Path = SLICES_FILE) -> list[Definition]:
    return cast("list[Definition]", json.loads(slices_file.read_text())["slices"])


def load(slices_file: Path = SLICES_FILE) -> list[Slice]:
    return [
        Slice(
            name=s["name"],
            paths=tuple(s["paths"].split()),
            ignore=tuple(flag.removeprefix("--ignore=") for flag in s["ignore"].split()),
            services=s["services"] == "true",
        )
        for s in definitions(slices_file)
    ]


def needs_services(path: str, slices: list[Slice]) -> bool:
    """Return False only when service-free slices alone own the path; an unowned file needs services."""
    owners = [s for s in slices if s.owns(path)]
    return not owners or any(s.services for s in owners)


def pool_members(name: str, slices_file: Path = SLICES_FILE) -> list[str]:
    """Return the slices that exchange tests with this one, itself included."""
    defs = definitions(slices_file)
    pool = next((s.get("pool") for s in defs if s["name"] == name), None)
    return [s["name"] for s in defs if s.get("pool") == pool] if pool else [name]


def pool_files(members: list[Definition], api_dir: Path) -> list[str]:
    """Return every test file in the folders a pool's slices share."""
    for key in (*POOL_NEEDS, "paths", "ignore"):
        if len({member.get(key, "") for member in members}) > 1:
            raise PlanError(f"pool {members[0]['pool']}: its slices differ in {key!r}")
    if members[0]["ignore"]:
        raise PlanError(f"pool {members[0]['pool']}: a pool takes whole folders, not --ignore")
    files = {
        path.relative_to(api_dir).as_posix()
        for root in members[0]["paths"].split()
        for path in (api_dir / root).rglob(TEST_FILE_GLOB)
    }
    if len(files) < len(members):
        raise PlanError(f"pool {members[0]['pool']}: {len(files)} files for {len(members)} slices")
    return sorted(files)


def pack(files: list[str], seconds: dict[str, float], count: int) -> list[list[str]]:
    """Pack longest first onto the lightest slice; an unmeasured file weighs the median file."""
    known = [seconds[f] for f in files if f in seconds]
    default = statistics.median(known) if known else 1.0
    groups: list[list[str]] = [[] for _ in range(count)]
    loads = [0.0] * count
    for path in sorted(files, key=lambda f: (-seconds.get(f, default), f)):
        lightest = loads.index(min(loads))
        groups[lightest].append(path)
        loads[lightest] += seconds.get(path, default)
    return [sorted(group) for group in groups]


def check_plan(groups: list[list[str]], files: list[str]) -> None:
    """Raise unless the groups hold every file exactly once."""
    planned = Counter(path for group in groups for path in group)
    wrong = {
        "dropped": sorted(set(files) - set(planned)),
        "not in the folders": sorted(set(planned) - set(files)),
        "listed twice": sorted(path for path, times in planned.items() if times > 1),
    }
    if found := "; ".join(f"{what}: {', '.join(paths)}" for what, paths in wrong.items() if paths):
        raise PlanError(f"test plan is wrong. {found}")


def batch_runs(repo: str) -> list[int]:
    """Return the newest green merge queue runs of ci.yml that ran this repo's own code."""
    listing = GitHub.from_env().get(
        f"repos/{repo}/actions/workflows/ci.yml/runs?event=push&status=success&per_page=100"
    )
    runs = []
    for run in records(listing, "workflow_runs"):
        head_repo = run.get("head_repository")
        if not str(run.get("head_branch")).startswith(QUEUE_BRANCH_PREFIX):
            continue
        if isinstance(head_repo, dict) and head_repo.get("full_name") == repo:
            runs.append(field_of(run, "id", int))
    return runs[:HISTORY_RUNS]


def fetch_timings(repo: str, out: Path) -> None:
    """Download the newest batch runs' timing artifacts, one directory per run id."""
    try:
        runs = batch_runs(repo)
    except GitHubError as err:
        print(f"::warning::test timings: the batch runs are unreadable ({err})")
        return

    def download(run_id: int) -> None:
        target = out / str(run_id)
        proc = subprocess.run(
            ["gh", "run", "download", str(run_id), "--repo", repo]
            + ["-p", f"{TIMINGS_PREFIX}*", "-D", str(target)],
            capture_output=True,
            check=False,
        )
        # A run with none, or half of one: neither is a snapshot to pack by.
        if proc.returncode:
            shutil.rmtree(target, ignore_errors=True)

    with ThreadPoolExecutor(max_workers=HISTORY_RUNS) as pool:
        list(pool.map(download, runs))
    print(f"test timings: searched {len(runs)} batch run(s)")


def read_timings(directory: str | None) -> dict[str, float]:
    """Return the seconds per test file of the newest run fetched, {} when there is none."""
    root = Path(directory) if directory else None
    fetched = [int(d.name) for d in root.iterdir()] if root and root.is_dir() else []
    for run_id in sorted(fetched, reverse=True):
        seconds: dict[str, float] = {}
        for record in Path(str(root), str(run_id)).rglob("*.json"):
            seconds.update(json.loads(record.read_text()))
        if seconds:
            print(f"test plan: timings from run {run_id}", file=sys.stderr)
            return seconds
    print(
        "::warning::test plan: no test timings readable; the pools are split by file count",
        file=sys.stderr,
    )
    return {}


def plan(defs: list[Definition], seconds: dict[str, float], api_dir: Path) -> None:
    """Replace each pooled slice's folders with its share of the pool's files."""
    for pool in dict.fromkeys(s["pool"] for s in defs if "pool" in s):
        members = [s for s in defs if s.get("pool") == pool]
        files = pool_files(members, api_dir)
        groups = pack(files, seconds, len(members))
        check_plan(groups, files)
        for member, group in zip(members, groups, strict=True):
            member["paths"] = " ".join(group)
            total = sum(seconds.get(path, 0.0) for path in group)
            print(
                f"test plan: {member['name']}: {len(group)} files, {total:.0f}s measured",
                file=sys.stderr,
            )


def narrowed(names: list[str], named: frozenset[str]) -> list[str]:
    """Return the slices that hold the named ones' tests: a pool packs its files anew every run."""
    if not named:
        return names
    if not named & set(names):
        raise PlanError(f"no slice of the gate is named {', '.join(sorted(named))}")
    wanted = {member for name in named for member in pool_members(name)}
    return [name for name in names if name in wanted]


def main(args: list[str]) -> int:
    directory = os.environ.get("TEST_TIMINGS_DIR")
    if args == ["history"]:
        fetch_timings(os.environ["GITHUB_REPOSITORY"], Path(os.environ["TEST_TIMINGS_DIR"]))
        return 0
    defs = definitions()
    # Only the full tier runs a slice, so only it has timings to miss.
    full = os.environ.get("CI_TIER", "full") == "full"
    plan(defs, read_timings(directory) if full else {}, API_DIR)
    named = only_checks.python_slices(only_checks.requested())
    for key, engines in (("python_slices", "false"), ("engine_slices", "true")):
        names = [s["name"] for s in defs if s["engines"] == engines]
        if engines == "false":
            names = narrowed(names, named)
        print(f"{key}={json.dumps(names, separators=(',', ':'))}")
    print(f"slice_defs={json.dumps({s['name']: s for s in defs}, separators=(',', ':'))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
