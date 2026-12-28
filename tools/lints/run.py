#!/usr/bin/env python3
"""Run the custom GAIA Python AST lints and fail loud with teaching messages.

Usage:
    uv run --project apps/api python tools/lints/run.py apps/api/app apps/api/tests [more/paths ...]
    uv run --project apps/api python tools/lints/run.py --repo-root /other/checkout /other/checkout/apps/api/app ...

Each failure prints the rule, why it exists, the offending file:line, the exact
remediation, and a doc pointer — so the fix is obvious without leaving the error.
A rule that crashes (say ``ast.parse`` hitting syntax the running interpreter
cannot parse) is reported with the rule name and the file it died on, while
every other rule still runs — one broken rule must not hide the others'
findings. Exits non-zero if any rule reports violations OR crashes. Stdlib
only; wired into the ``static-python`` CI job and the api pre-commit config.

A rule that reads the scanned tree's own pyproject.toml (docstring-content, for
its ruff per-file-ignores exemptions) auto-detects the repo root by walking up
from the first scanned file. ``--repo-root`` overrides that for the rare case
where auto-detection can't find it (e.g. a scanned file living outside any
checkout with a pyproject.toml).
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import contextlib
from dataclasses import dataclass
import gc
import importlib
import multiprocessing
import os
from pathlib import Path
import sys
import traceback
from types import ModuleType

# The rules parse app sources with the *running* interpreter's ``ast``, so an
# older python is not a degraded run — it crashes rules on syntax it cannot
# parse and stops matching CI. Fail loud here rather than diverge silently.
REQUIRED_PYTHON = (3, 12)
if sys.version_info < REQUIRED_PYTHON:
    _required = f"{REQUIRED_PYTHON[0]}.{REQUIRED_PYTHON[1]}"
    _running = f"{sys.version_info.major}.{sys.version_info.minor}"
    raise SystemExit(
        f"tools/lints/run.py needs Python {_required}+ (the version CI runs), got {_running} "
        f"at {sys.executable} — rerun with: uv run --project apps/api python tools/lints/run.py "
        f"{' '.join(sys.argv[1:]) or 'apps/api/app'}"
    )

from _common import Violation, display, iter_python_files, parse_module, report_rule, walk
import after_commit_effects
import comment_slop
import comms_graph_owner
import dead_columns
import dead_model_fields
import docstring_slop
import mutation_pragmas
import no_service_classes
import no_silent_fallback
import provider_boundary
import repository_boundaries
import repository_mapping
import route_contract
import sql_boundary
import sql_reserved_words
import table_registry
import timezone_parse_display_only
import tool_dump_boundary
import unit_required
import wide_events_logging
import workspace_boundary

RULES = (
    route_contract,
    no_service_classes,
    wide_events_logging,
    repository_boundaries,
    sql_boundary,
    table_registry,
    sql_reserved_words,
    comms_graph_owner,
    workspace_boundary,
    no_silent_fallback,
    provider_boundary,
    tool_dump_boundary,
    timezone_parse_display_only,
    docstring_slop,
    comment_slop,
    mutation_pragmas,
    unit_required,
    after_commit_effects,
    dead_columns,
    repository_mapping,
    dead_model_fields,
)

# Rules whose check only reads the paths it is handed, so a file list can be
# split across workers. Everything else reads a whole-app index and runs once.
_FILE_LOCAL_RULES = frozenset(
    {
        "comment_slop",
        "comms_graph_owner",
        "mutation_pragmas",
        "no_service_classes",
        "no_silent_fallback",
        "provider_boundary",
        "repository_boundaries",
        "route_contract",
        "sql_boundary",
        "sql_reserved_words",
        "table_registry",
        "timezone_parse_display_only",
        "tool_dump_boundary",
        "wide_events_logging",
        "workspace_boundary",
    }
)
# Splits across workers like them, but judges a file by a registry an edit elsewhere can change.
_READS_A_REGISTRY = frozenset({"table_registry"})
# Rules that index the whole app to judge one file: `--staged`, the commit hook, leaves them out.
_WHOLE_APP_RULES = frozenset(
    {
        "after_commit_effects",
        "dead_columns",
        "dead_model_fields",
        "repository_mapping",
        "unit_required",
    }
)
# Rules that derive the same index from the app: run by one worker, which builds it once.
_SHARED_INDEX = (
    ("unit_required", "after_commit_effects"),
    ("dead_columns", "repository_mapping", "dead_model_fields"),
)
# changes.sh's answer when the rules or the CI harness changed: read every file.
FULL_SCAN = "__FULL__"
# Each worker copies the trees it touches: 8 peaked at 3.8 GB and were no faster.
MAX_WORKERS = 4
MIN_FILES_FOR_PARALLEL = 200
CHUNKS_PER_WORKER = 2


@dataclass(frozen=True)
class _Crash:
    location: str
    type_name: str
    message: str
    trace: str


@dataclass(frozen=True)
class _Task:
    module: str
    chunk: int
    paths: tuple[Path, ...]
    repo_root: Path | None


@dataclass(frozen=True)
class _TaskResult:
    module: str
    chunk: int
    violations: list[Violation]
    crash: _Crash | None


def _run_task(task: _Task) -> _TaskResult:
    """Run one rule chunk; a crash is returned, never raised."""
    module = importlib.import_module(task.module)
    if task.repo_root is not None and hasattr(module, "set_repo_root"):
        module.set_repo_root(task.repo_root)
    try:
        violations = module.check(list(task.paths))
    except Exception as exc:
        return _TaskResult(
            task.module,
            task.chunk,
            [],
            _Crash(
                location=_crash_location(exc),
                type_name=type(exc).__name__,
                message=str(exc),
                trace=traceback.format_exc(),
            ),
        )
    return _TaskResult(task.module, task.chunk, violations, None)


def _run_batch(batch: list[_Task]) -> list[_TaskResult]:
    return [_run_task(task) for task in batch]


def _batches(tasks: list[_Task]) -> list[list[_Task]]:
    """Put the tasks that share an index in one worker's turn, and first: they are the longest."""
    shared = [[task for task in tasks if task.module in group] for group in _SHARED_INDEX]
    together = {module for group in _SHARED_INDEX for module in group}
    return [batch for batch in shared if batch] + [
        [task] for task in tasks if task.module not in together
    ]


def _worker_count(file_count: int) -> int:
    cpu = os.cpu_count() or 1
    if file_count < MIN_FILES_FOR_PARALLEL or cpu < 2:
        return 1
    if "fork" not in multiprocessing.get_all_start_methods():
        return 1
    return min(cpu, MAX_WORKERS, len(RULES))


def _chunks(module: ModuleType, scope: list[Path], workers: int) -> list[list[Path]]:
    if module.__name__ not in _FILE_LOCAL_RULES or workers == 1 or len(scope) < 64:
        return [scope]
    count = min(CHUNKS_PER_WORKER * workers, len(scope))
    size = (len(scope) + count - 1) // count
    return [scope[start : start + size] for start in range(0, len(scope), size)]


def _preload(files: list[Path]) -> None:
    """Parse and walk every file before forking, so the workers inherit one copy of each tree."""
    gc.disable()
    for path in files:
        # Not swallowed: a failed parse is not cached, so the rule that reads it crashes and reports.
        with contextlib.suppress(OSError, SyntaxError, ValueError):
            walk(parse_module(path))
    gc.freeze()
    gc.enable()


def _changed_files() -> frozenset[Path] | None:
    """Return the files changes.sh hands the check in $CHANGED_FILES; None means all of them."""
    handed = os.environ.get("CHANGED_FILES")
    if handed is None or handed.strip() == FULL_SCAN:
        return None
    return frozenset(Path(line).resolve() for line in handed.splitlines() if line)


def _scope(module: ModuleType, scope: list[Path], changed: frozenset[Path] | None) -> list[Path]:
    """Narrow a file-local rule to the changed files: an unchanged one cannot start failing it."""
    if changed is None or module.__name__ not in _FILE_LOCAL_RULES - _READS_A_REGISTRY:
        return scope
    return [path for path in scope if path in changed]


def _tasks(
    module: ModuleType, scope: list[Path], repo_root: Path | None, workers: int
) -> list[_Task]:
    return [
        _Task(module.__name__, index, tuple(chunk), repo_root)
        for index, chunk in enumerate(_chunks(module, scope, workers))
    ]


def _report(
    rules: tuple[ModuleType, ...], results: dict[str, list[_TaskResult]]
) -> tuple[int, list[str]]:
    """Report each rule's outcome in RULES order; return the violation total and crash list."""
    total = 0
    crashed: list[str] = []
    for module in rules:
        ordered = sorted(results[module.__name__], key=lambda result: result.chunk)
        crash = next((result.crash for result in ordered if result.crash is not None), None)
        if crash is not None:
            crashed.append(f"{module.RULE} ({crash.location})")
            print(
                f"\n✗ {module.RULE} — crashed while checking {crash.location}; remaining rules still ran",
                file=sys.stderr,
            )
            print(f"    {crash.type_name}: {crash.message}", file=sys.stderr)
            sys.stderr.write(crash.trace)
            continue
        violations = [violation for result in ordered for violation in result.violations]
        if violations:
            total += len(violations)
            report_rule(module.RULE, module.WHY, module.DOC, violations)
    return total, crashed


def _crash_location(exc: Exception) -> str:
    """Best-effort ``file:line`` for a rule crash.

        ``ast.parse`` and the per-file reads both attach the offending path to the
    exception they raise (``SyntaxError.filename`` / ``OSError.filename``); for
    anything else the name is "unknown file" and the printed traceback says which
    file was being checked.
    """
    filename = getattr(exc, "filename", None)
    if not isinstance(filename, str):
        return "unknown file"
    shown = display(Path(filename))
    lineno = getattr(exc, "lineno", None)
    return f"{shown}:{lineno}" if isinstance(lineno, int) else shown


def _rules(staged: bool) -> tuple[ModuleType, ...]:
    return tuple(r for r in RULES if not (staged and r.__name__ in _WHOLE_APP_RULES))


def _parse_args(argv: list[str]) -> tuple[list[Path], Path | None]:
    """Split ``--repo-root PATH`` (or ``--repo-root=PATH``) out of the positional paths."""
    repo_root: Path | None = None
    positional: list[str] = []
    args = iter(argv)
    for arg in args:
        if arg == "--repo-root":
            repo_root = Path(next(args)).resolve()
        elif arg.startswith("--repo-root="):
            repo_root = Path(arg.partition("=")[2]).resolve()
        else:
            positional.append(arg)
    paths = [Path(a) for a in positional] or [Path("apps/api/app"), Path("apps/api/tests")]
    return paths, repo_root


def main(argv: list[str]) -> int:
    """Run every rule over the given paths; return non-zero on any violation or crash.

    --staged runs only the rules that read just the files they are handed.
    """
    rules = _rules("--staged" in argv)
    paths, repo_root = _parse_args([arg for arg in argv if arg != "--staged"])
    files = iter_python_files(paths)
    # A rule that sets INCLUDES_TESTS governs the test tree too (the
    # docstring/comment rules); every other rule keeps the non-test list.
    files_with_tests = iter_python_files(paths, include_tests=True)

    workers = _worker_count(len(files))
    changed = _changed_files()
    tasks: list[_Task] = []
    for module in rules:
        tree = files_with_tests if getattr(module, "INCLUDES_TESTS", False) else files
        scope = _scope(module, tree, changed)
        tasks.extend(_tasks(module, scope, repo_root, workers))

    if workers > 1:
        # The rules that read the tests too parse those as they go (read_module).
        _preload(files)
        with ProcessPoolExecutor(
            max_workers=workers,
            mp_context=multiprocessing.get_context("fork"),
            # Syntax trees hold no cycles, so a collection frees nothing.
            initializer=gc.disable,
        ) as pool:
            outcomes = [done for batch in pool.map(_run_batch, _batches(tasks)) for done in batch]
    else:
        outcomes = _run_batch(tasks)

    results: dict[str, list[_TaskResult]] = {}
    for outcome in outcomes:
        results.setdefault(outcome.module, []).append(outcome)
    total, crashed = _report(rules, results)

    if total or crashed:
        summary = f"{total} custom-lint violation(s) across {len(rules)} rule(s)"
        if crashed:
            summary += f"; {len(crashed)} rule(s) crashed: {', '.join(crashed)}"
        print(
            f"\n{summary}. See tools/lints/README.md for each rule's rationale and remediation.",
            file=sys.stderr,
        )
        _write_summary(False, total, len(crashed), len(files))
        return 1

    print(f"custom python lints: {len(rules)} rules passed on {len(files)} files")
    _write_summary(True, 0, 0, len(files))
    return 0


def _write_summary(ok: bool, total: int, crash_count: int, file_count: int) -> None:
    """Minimal human-facing lane summary for $GITHUB_STEP_SUMMARY."""

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary:
        return
    try:
        with open(summary, "a", encoding="utf-8") as f:
            if ok:
                f.write(
                    f"### Custom Python lints — ✅ passed ({len(RULES)} rules, {file_count} files)\n"
                )
            else:
                # A crashed rule checked nothing, so naming only the violation
                # count would render a crash-only run as "0 violation(s)" — the
                # lane summary would read like a pass.
                crashes = f", {crash_count} rule(s) crashed" if crash_count else ""
                f.write(
                    f"### Custom Python lints — ❌ {total} violation(s){crashes} "
                    f"({len(RULES)} rules)\n"
                )
                f.write("See `tools/lints/README.md` for rationale and remediation.\n")
    except OSError:
        pass


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
