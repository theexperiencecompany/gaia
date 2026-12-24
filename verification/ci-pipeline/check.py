"""Check our GitHub workflows and CI scripts in every order of events.

check.py            what CI runs: the pipeline as it is, then each known bug put
                    back into a copy of it, which its rule must catch
check.py --history  every past incident on the commit before its fix; needs the
                    full git history and about five minutes
check.py --long     the pipeline as it is, 20 minutes for each search

A search that runs out of time passes and says so. Docs: the formal-verification
skill, "CI pipeline".
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CHECKED = (".github", "scripts/ci")
SECONDS = 40
# Only a missed bug runs this long; on a busy runner a catch takes a few times its usual seconds.
BUG_SECONDS = 400
LONG_SECONDS = 1200
# tla-go's exit codes.
CLEAN, BROKEN, UNFINISHED = 0, 1, 3


@dataclass(frozen=True)
class Search:
    """One search: a model, how much happens in it, and which deploys and rules it covers."""

    model: str
    case: str = ""
    parts: str = ""
    rules: str = ""

    def __str__(self) -> str:
        return " ".join(filter(None, (self.model, self.case or "merges", self.parts)))


@dataclass(frozen=True)
class Bug:
    """A bug and the search whose rule must catch it."""

    name: str
    search: Search
    # Text to undo in a copy of today's files: (file, text, what it was before).
    edits: tuple[tuple[str, str, str], ...] = ()
    # Or the commit that fixed it.
    fix: str = ""


@dataclass
class Outcome:
    ok: bool
    line: str
    log: str = field(default="", repr=False)


TODAY = [
    Search("deploys", "busy", "web"),
    Search("deploys", "dispatch"),
    Search("deploys", "stuck", "api"),
    Search("deploys", "both"),
    Search("deploys", "rerun", "link pages"),
    Search("verdicts", "queue"),
    Search("verdicts", "pull"),
]

WORKFLOWS = ".github/workflows/"
RUNNER = "scripts/ci/runner.py"
BUGS = [
    Bug(
        "#1089 a skipped lane skips every deploy",
        Search("deploys", "", "api", "EverythingShips"),
        (
            (
                WORKFLOWS + "build.yml",
                "if: ${{ !cancelled() && inputs.phase != 'build' && needs.deployment-plan.result",
                "if: ${{ inputs.phase != 'build' && needs.deployment-plan.result",
            ),
        ),
    ),
    Bug(
        "#1844 a run started by hand on a branch asks for production",
        Search("deploys", "dispatch", "web", "NoFalseRed"),
        (
            (
                WORKFLOWS + "web-build.yml",
                "(github.ref == 'refs/heads/master' && (github.event_name == 'push' || github.event_name == 'workflow_dispatch'))",
                "(github.event_name == 'push' || github.event_name == 'workflow_dispatch')",
            ),
        ),
    ),
    Bug(
        "#2069 a deploy of a commit master has left",
        Search("deploys", "", "api", "NoWastedDeploy"),
        ((WORKFLOWS + "deploy-swarm-prod.yml", "deploy.sh freshness", "deploy.sh --help"),),
    ),
    Bug(
        "#2581 an older deploy takes the newest one's place",
        Search("deploys", "busy", "web", "EverythingShips"),
        ((WORKFLOWS + "build.yml", "  queue: max\n", ""),),
    ),
    Bug(
        "#2581 a re-run puts older link pages back",
        Search("deploys", "rerun", "link pages", "NothingWrong"),
        ((WORKFLOWS + "ci.yml", "deploy.sh freshness", "deploy.sh --help"),),
    ),
    Bug(
        "a deploy that gets stuck after the last look for one stays",
        Search("deploys", "stuck", "api", "EverythingShips"),
        (("scripts/ci/deploy.sh", '[[ "$started" == true ]] && break', "break"),),
    ),
    Bug(
        "freeing a stuck backend deploy cuts off the web deploy",
        Search("deploys", "both", "", "NothingWrong"),
        (("scripts/ci/deploy.sh", "((age <= limit || writing > 0))", "((age <= limit))"),),
    ),
    Bug(
        "#2581 a base change during CI's last second",
        Search("verdicts", "pull", "", "NothingWrong"),
        (
            (
                RUNNER,
                '        _cancel(gh, repo, run_id, "rescoped")\n',
                '        gh.post(f"{run}/force-cancel")\n',
            ),
        ),
    ),
    Bug(
        "a batch cancels the runs of batches still in the queue",
        Search("verdicts", "queue", "", "EveryoneGetsAVerdict"),
        ((RUNNER, "        and branch not in live\n", ""),),
    ),
]

HISTORY = [
    Bug("#1089", Search("deploys", "", "api", "EverythingShips"), fix="03f5c30eb62"),
    Bug("#1345", Search("deploys", "stuck", "api", "EverythingShips"), fix="a27e53cb658"),
    Bug("#1520", Search("deploys", "", "api", "EverythingShips"), fix="b19e52f3482"),
    Bug("#1844", Search("deploys", "dispatch", "api", "NoFalseRed"), fix="62756e38329"),
    Bug("#1917", Search("deploys", "", "api,web", "EverythingShips"), fix="28546b42551"),
    Bug("#1927", Search("deploys", "", "link pages", "EverythingShips"), fix="26e3011aae6"),
    Bug("#2069", Search("deploys", "", "api", "NoWastedDeploy"), fix="546a95b24d2"),
    Bug("#2218", Search("verdicts", "queue", "", "EveryoneGetsAVerdict"), fix="9a0fd7538c5"),
    Bug("#2581", Search("deploys", "busy", "web", "EverythingShips"), fix="5b1a93bd786"),
]


def run(search: Search, repo: Path, version: str, seconds: int, workers: int) -> tuple[int, str]:
    proc = subprocess.run(
        [
            *("go", "tool", "tla-go", "-max-tasks", "1", "-workers", str(workers)),
            *("-time", f"{seconds}s", f"./{search.model}"),
        ],
        cwd=HERE,
        env=os.environ
        | {
            "PIPELINE_REPO": str(repo),
            "PIPELINE_VERSION": version,
            "PIPELINE_CASE": search.case,
            "PIPELINE_PARTS": search.parts,
            "PIPELINE_RULES": search.rules,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout + proc.stderr


def size(log: str) -> str:
    lines = [line for line in log.splitlines() if "distinct states found" in line]
    return lines[-1] if lines else "it did not run"


def check_today(search: Search, repo: Path, seconds: int, workers: int) -> Outcome:
    code, log = run(search, repo, "today", seconds, workers)
    if code == CLEAN:
        return Outcome(True, f"ok       {search}: every order checked. {size(log)}")
    if code == UNFINISHED:
        return Outcome(True, f"ok       {search}: nothing found in the time it had. {size(log)}")
    return Outcome(False, f"FAILED   {search}", log)


def check_bug(bug: Bug, repo: Path, version: str, seconds: int, workers: int) -> Outcome:
    code, log = run(bug.search, repo, version, seconds, workers)
    if code == BROKEN and f"Invariant {bug.search.rules} is violated" in log:
        return Outcome(True, f"ok       caught: {bug.name}. {size(log)}")
    return Outcome(False, f"MISSED   {bug.name}: {bug.search.rules} should break", log)


def copy_today(to: Path) -> Path:
    for part in CHECKED:
        shutil.copytree(ROOT / part, to / part, ignore=shutil.ignore_patterns("__pycache__"))
    return to


def undo(bug: Bug, repo: Path) -> None:
    for name, text, was in bug.edits:
        file = repo / name
        source = file.read_text()
        if text not in source:
            raise SystemExit(
                f"{name} no longer contains {text!r}, which check.py removes to put back "
                f"{bug.name!r}: point its edit in BUGS at the line that prevents that bug now"
            )
        file.write_text(source.replace(text, was))


def checkout(commit: str, to: Path) -> Path:
    to.mkdir()
    archive = to / "files.tar"
    subprocess.run(["git", "archive", "-o", str(archive), commit, *CHECKED], cwd=ROOT, check=True)
    with tarfile.open(archive) as tar:
        tar.extractall(to, filter="data")
    return to


def main() -> int:
    parser = argparse.ArgumentParser(description="Model checks of our CI pipeline.")
    parser.add_argument("--history", action="store_true", help="find every past incident again")
    parser.add_argument("--long", action="store_true", help="search today's pipeline for longer")
    args = parser.parse_args()

    cores = os.cpu_count() or 4
    jobs: list[Callable[[], Outcome]] = []
    with tempfile.TemporaryDirectory(prefix="ci-pipeline-") as tmp:
        today = copy_today(Path(tmp) / "today")
        if args.history:
            for bug in HISTORY:
                old = checkout(f"{bug.fix}^", Path(tmp) / bug.fix)
                jobs.append(lambda b=bug, r=old: check_bug(b, r, b.fix, LONG_SECONDS, cores))
        elif args.long:
            jobs += [lambda s=s: check_today(s, today, LONG_SECONDS, cores) for s in TODAY]
        else:
            jobs += [lambda s=s: check_today(s, today, SECONDS, 1) for s in TODAY]
            for i, bug in enumerate(BUGS):
                broken = copy_today(Path(tmp) / f"bug{i}")
                undo(bug, broken)
                jobs.append(lambda b=bug, r=broken, i=i: check_bug(b, r, f"bug{i}", BUG_SECONDS, 1))
        failed = 0
        with ThreadPoolExecutor(1 if args.history or args.long else cores) as pool:
            for outcome in pool.map(lambda job: job(), jobs):
                print(outcome.line, flush=True)
                if not outcome.ok:
                    print(outcome.log, flush=True)
                    failed += 1
    print(f"{len(jobs) - failed} of {len(jobs)} as they should be")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
