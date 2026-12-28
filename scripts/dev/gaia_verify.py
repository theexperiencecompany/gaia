#!/usr/bin/env python3
"""mise ci:local — run the CI checks this change reaches, through nx, as CI runs them.

Every check is an nx target whose metadata.ci names its ci.yml job and status
(tools/ci/project.json and the code projects' targets). This selects with the
same nx answer CI's detect publishes and runs the same tasks the same way
(nx_affected.run), so local and CI cannot disagree. A check whose target has no
command (a workflow step that needs a live secret) stays CI's and is listed as such.

A check that passed on these exact changes is not run again (lib/local_passes.py), and a test
suite nearly every change reaches runs only when its own code changed (metadata.ci.local_paths).

Usage:
  mise ci:local [--json] [--all] [--only a,b] [--skip a,b] [--with-heavy]
              [--fresh] [--list] [--dry-run] [--base REF]

Exit codes: 0 = every check that ran passed; 1 = a check failed;
            2 = bad usage, or nx could not run a check (not a code verdict).
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from lib import local_passes, nx_affected

SCHEMA_VERSION = 2
LOG_ROOT = "verify-logs"
# A PR's checks run by default; --with-heavy adds the builds, tests and audits.
HEAVY_JOBS = frozenset({"scan", "ts-build-test", "web-test"})
# What a change meets before master: its PR, then the merge queue.
LOCAL_EVENTS = ("pull_request", "merge_group")


def eprint(*args: str) -> None:
    print(*args, file=sys.stderr, flush=True)


def _die(msg: str) -> None:
    eprint(msg)
    sys.exit(2)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, timeout=30, cwd=root, check=False
    )


def pick_base(root: Path, explicit: str | None) -> str:
    """Resolve the base ref: --base flag > $GH_BASE > current PR's base via gh > origin/master."""
    if explicit:
        return explicit
    env_base = os.environ.get("GH_BASE")
    if env_base:
        return env_base
    try:
        proc = subprocess.run(
            ["gh", "pr", "view", "--json", "baseRefName", "--jq", ".baseRefName"],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=root,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return f"origin/{proc.stdout.strip()}"
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return "origin/master"


def changed_files(root: Path, base: str) -> list[str]:
    """List the branch's diff from its merge-base with `base`, plus uncommitted and untracked files."""
    branch = _git(root, "diff", "--name-only", f"{base}...HEAD")
    if branch.returncode != 0:
        _die(f"base '{base}' is unusable ({branch.stderr.strip()[:200]}); pass --base")
    files = branch.stdout.splitlines()
    files += _git(root, "diff", "--name-only", "HEAD").stdout.splitlines()
    files += _git(root, "ls-files", "--others", "--exclude-standard").stdout.splitlines()
    return list(dict.fromkeys(f for f in files if f.strip()))


def local_checks() -> dict[str, list[nx_affected.Check]]:
    """Each check nx runs before master, by its status name."""
    by_name: dict[str, list[nx_affected.Check]] = {}
    for check in nx_affected.checks().values():
        if (
            check.check
            and check.command
            and any(check.runs_on(event, None) for event in LOCAL_EVENTS)
        ):
            by_name.setdefault(check.check, []).append(check)
    return dict(sorted(by_name.items()))


def ci_only_checks() -> list[str]:
    """Name the checks only a workflow step runs: their target has no command ci:local can run."""
    return sorted({c.check for c in nx_affected.checks().values() if c.check and not c.command})


def _names(raw: str, flag: str, known: dict[str, list[nx_affected.Check]]) -> set[str]:
    names = {s.strip() for s in raw.split(",") if s.strip()}
    if raw and not names:
        _die(f"usage error: {flag} given but no check names parsed")
    missing = names - set(known)
    if missing:
        _die(f"usage error: unknown checks: {sorted(missing)}. `mise ci:local --list` shows them.")
    return names


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run GAIA's CI checks locally, through nx.")
    parser.add_argument("--json", action="store_true", help="emit only the JSON report on stdout")
    parser.add_argument("--all", action="store_true", help="every check, changed or not")
    parser.add_argument(
        "--only",
        default="",
        help="comma-separated checks to run, changed or not; a check that scans only "
        "the changed files still skips when none are its own",
    )
    parser.add_argument("--skip", default="", help="comma-separated checks to leave out")
    parser.add_argument(
        "--with-heavy", action="store_true", help=f"include {', '.join(sorted(HEAVY_JOBS))}"
    )
    parser.add_argument(
        "--fresh", action="store_true", help="run checks that already passed on these changes too"
    )
    parser.add_argument("--list", action="store_true", help="print every check and exit")
    parser.add_argument("--dry-run", action="store_true", help="show the plan; run nothing")
    parser.add_argument("--base", help="git ref to diff against (default: PR base, origin/master)")
    return parser.parse_args()


def print_table(known: dict[str, list[nx_affected.Check]]) -> None:
    for name, parts in known.items():
        job = parts[0].job
        heavy = " (heavy)" if job in HEAVY_JOBS else ""
        print(f"{name:28} {job + heavy:28} {', '.join(p.task for p in parts)}")
    print(f"\nRun only in CI (a workflow step): {', '.join(ci_only_checks())}")
    print("\nWhole CI jobs, which ci:local does not run: how to run each here, or why it can't")
    for job, line in whole_job_lanes().items():
        print(f"  {job:26} {line}")


def whole_job_lanes() -> dict[str, str]:
    """Each CI job that is one gate task, not checks: its local command, or why it has none."""
    lanes: dict[str, str] = {}
    for check in sorted(nx_affected.checks().values(), key=lambda c: c.task):
        if check.check:
            continue
        if check.local:
            lanes[check.job] = f"run: {check.local}"
        elif check.why_not_local:
            lanes[check.job] = f"not here: {check.why_not_local}"
        elif check.command:
            lanes[check.job] = f"run: pnpm nx run {check.task}"
        else:
            lanes.setdefault(check.job, f"no local route recorded on {check.task}'s metadata.ci")
    return dict(sorted(lanes.items()))


def _own_code_changed(parts: list[nx_affected.Check], files: list[str]) -> bool:
    return any(not p.local_paths or any(f.startswith(p.local_paths) for f in files) for p in parts)


def plan(
    known: dict[str, list[nx_affected.Check]],
    affected: set[str] | None,
    args: argparse.Namespace,
    files: list[str],
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Each check to run and its tasks, and each check left out with why."""
    only = _names(args.only, "--only", known)
    skip = _names(args.skip, "--skip", known)
    run: dict[str, list[str]] = {}
    left_out: dict[str, str] = {}
    for name, parts in known.items():
        tasks = [p.task for p in parts if affected is None or p.task in affected]
        if only and name not in only:
            continue
        if name in skip:
            left_out[name] = "--skip"
        elif not only and parts[0].job in HEAVY_JOBS and not args.with_heavy:
            left_out[name] = "heavy (--with-heavy)"
        elif not tasks:
            left_out[name] = "unchanged"
        elif not (only or args.all or args.with_heavy or _own_code_changed(parts, files)):
            left_out[name] = f"its own code is unchanged, CI runs it (--only {name})"
        else:
            run[name] = tasks
    return run, left_out


def leave_out_passed(
    to_run: dict[str, list[str]], left_out: dict[str, str], passes: local_passes.Passes
) -> None:
    """Move every check that already passed on exactly these changes from to_run to left_out."""
    for name in [n for n, tasks in to_run.items() if all(map(passes.recorded, tasks))]:
        del to_run[name]
        left_out[name] = "already passed on these changes (--fresh runs it)"


def select_changes(files: list[str], args: argparse.Namespace) -> nx_affected.Selection:
    """Ask nx which tasks the changed files reach; --all reaches every check without asking."""
    if args.all or not files:
        return nx_affected.Selection(tasks={})
    # One path per line on stdin: `--files` splits a name at its commas and spaces.
    return nx_affected.select(["--stdin"], stdin="\n".join(files))


def _nx_parallel(root: Path) -> int:
    out = subprocess.run(
        [sys.executable, "scripts/ci/runner.py", "parallel", "--nx"],
        capture_output=True,
        text=True,
        cwd=root,
        check=True,
    ).stdout
    return int(out.strip())


def _outcome(tasks: list[str], results: dict[str, nx_affected.TaskResult]) -> str:
    if any(task not in results for task in tasks):
        return "error"
    return "passed" if all(results[t]["status"] in nx_affected.PASSED for t in tasks) else "failed"


def run_report(
    to_run: dict[str, list[str]],
    left_out: dict[str, str],
    results: dict[str, nx_affected.TaskResult],
    log_dir: Path,
    root: Path,
) -> list[dict[str, object]]:
    """Write each check's log and return one report entry per check, left-out ones included."""
    report: list[dict[str, object]] = []
    for name, check_tasks in to_run.items():
        log_file = log_dir / f"{name}.log"
        log_file.write_text("".join(results[t]["output"] for t in check_tasks if t in results))
        report.append(
            {
                "name": name,
                "status": _outcome(check_tasks, results),
                "tasks": check_tasks,
                "logFile": str(log_file.relative_to(root)),
            }
        )
    return report + [
        {"name": name, "status": "skipped", "reason": why} for name, why in left_out.items()
    ]


def print_summary(report: list[dict[str, object]], counts: dict[str, int], logs: Path) -> None:
    for r in report:
        if r["status"] != "skipped":
            print(f"  {str(r['status']).upper():7} {r['name']}  ({r['logFile']})")
    failing = [str(r["name"]) for r in report if r["status"] in ("failed", "error")]
    print(
        f"\nci:local: {counts['passed']} passed, {counts['failed']} failed, "
        f"{counts['error']} did not run, {counts['skipped']} left out (logs: {logs}/)"
    )
    print(f"CI only (a workflow step runs them): {', '.join(ci_only_checks())}")
    if failing:
        print(f"NEXT: fix them, then: mise ci:local --only {','.join(failing)}")


def json_summary(
    base: str,
    started_at: datetime,
    files: list[str],
    report: list[dict[str, object]],
    counts: dict[str, int],
    logs: Path,
) -> dict[str, object]:
    return {
        "schema_version": SCHEMA_VERSION,
        "base": base,
        "started_at": started_at.isoformat(),
        "totalMs": int((datetime.now(UTC) - started_at).total_seconds() * 1000),
        "changedFileCount": len(files),
        "summary": counts,
        "checks": report,
        "ciOnly": ci_only_checks(),
        "logDir": str(logs),
    }


def hand_off(
    selection: nx_affected.Selection, base: str, log_dir: Path, *, whole_tree: bool
) -> None:
    """Export what detect hands a CI job (JOB_TASKS, …, and the task-files file), from the same nx answer."""
    detected = nx_affected.outputs(selection, LOCAL_EVENTS[0], None)
    os.environ.update({key.upper(): value for key, value in detected.items()})
    scoped = (
        dict.fromkeys(nx_affected.checks(), nx_affected.FULL_SCAN)
        if whole_tree
        else nx_affected.task_files(selection)
    )
    task_files = log_dir / "task-files.json"
    task_files.write_text(json.dumps(scoped))
    os.environ[nx_affected.TASK_FILES_ENV] = str(task_files)
    # changes.sh resolves its base before it reads the map, and defaults to master.
    os.environ["GAIA_PR_BASE"] = base
    # This run's verdicts, as a CI job's go to its own RUNNER_TEMP: never the checkout's
    # shared verify-logs/verdicts, which a harness test running beside them watches.
    os.environ["GAIA_VERDICT_DIR"] = str(log_dir / "verdicts")


def main() -> int:
    args = _parse_args()
    root = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").stdout.strip() or ".")
    known = local_checks()
    if args.list:
        print_table(known)
        return 0

    def say(msg: str) -> None:
        if not args.json:
            print(msg, flush=True)

    base = pick_base(root, args.base)
    files = changed_files(root, base)
    # --only plans without nx, so a dry run never asks it; a real run still hands each check its files.
    selection = None if args.only else select_changes(files, args)
    affected = None if args.all or selection is None else set(selection.tasks)
    to_run, left_out = plan(known, affected, args, files)
    passes = local_passes.Passes.of(root, base, selection.tasks if selection else {})
    if not (args.fresh or args.only or args.all):
        leave_out_passed(to_run, left_out, passes)
    say(f"ci:local: base={base} changed_files={len(files)} checks={len(to_run)} of {len(known)}")
    for name, why in left_out.items():
        say(f"  - {name}: {why}")
    if args.dry_run:
        for name, tasks in to_run.items():
            say(f"  would run {name}: {', '.join(tasks)}")
        return 0

    if selection is None:
        selection = select_changes(files, args)
        passes = local_passes.Passes.of(root, base, selection.tasks)
    started_at = datetime.now(UTC)
    log_dir = root / LOG_ROOT / (started_at.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}")
    log_dir.mkdir(parents=True, exist_ok=True)
    hand_off(selection, base, log_dir, whole_tree=args.all)
    tasks = [task for check_tasks in to_run.values() for task in check_tasks]
    for task in tasks:
        passes.forget(task)
    results: dict[str, nx_affected.TaskResult] = {}

    def on_done(task: str, result: nx_affected.TaskResult) -> None:
        results[task] = result
        # A file that became changed while the check ran is one its key does not name.
        if result["status"] in nx_affected.PASSED and changed_files(root, base) == files:
            passes.record(task)
        verdict = "pass" if result["status"] in nx_affected.PASSED else "FAIL"
        took = f"{result['seconds']:6.1f}s" if "seconds" in result else " " * 7
        say(f"  {verdict:5} {took} {task}")

    nx_affected.run(tasks, _nx_parallel(root), on_done)

    report = run_report(to_run, left_out, results, log_dir, root)
    counts = {
        k: sum(r["status"] == k for r in report) for k in ("passed", "failed", "error", "skipped")
    }
    if args.json:
        summary = json_summary(base, started_at, files, report, counts, log_dir.relative_to(root))
        print(json.dumps(summary, indent=2))
    else:
        print_summary(report, counts, log_dir.relative_to(root))
    if counts["failed"]:
        return 1
    return 2 if counts["error"] else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except nx_affected.NxFailedError as exc:
        _die(f"ci:local: {exc}")
