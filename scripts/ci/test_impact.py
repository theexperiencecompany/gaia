#!/usr/bin/env python3
"""Coverage-based test impact selection.

A PR currently pays for all ~12k pytest tests in apps/api (~110-150s of pytest
at 16 workers on the home runner) to learn about a diff that usually touches
three files. This script turns a coverage database recorded WITH dynamic
contexts (``--cov-context=test``) into a source-file -> test-ids map, and then
turns a diff into the subset of tests that can actually see the change.

Five subcommands:

  record --coverage-db .coverage.unit --out test-impact-map-unit.json
      Read a coverage DB and emit the map.

  fetch
      Download the newest AVAILABLE map artifact for this slice into the
      per-job map dir ($MAP_DIR, else $RUNNER_TEMP/test-impact-map):
      the newest trusted master or merge-queue run is tried first, then each older one in
      order until a map lands. One run whose artifact is missing (deleted,
      expired, or a recording that did not upload) must not force the whole
      slice.

  select
      Diff HEAD against the commit the map was recorded at and write the
      slice's selection file — a list of pytest node ids or the line ``ALL``.

  selection-path
      Print where that file lives, so `pytest.sh slice` reads it without
      re-deriving the path: $RUNNER_TEMP/test-impact on a runner, which is
      per-job, so a selection an earlier job left in the box's persistent
      workspace can never narrow a later run; apps/api/.test-impact off one.

  retry-scope --lastfailed <pytest cache file> --out <file>
      In the merge queue, decide whether a red slice's failed tests are all
      out of the diff's reach; if so write them to --out for ONE isolated
      retry, which `pytest.sh slice` runs. Every doubt means no retry.

`fetch`, `select` and `retry-scope` read their inputs from the environment (SLICE_NAME,
SLICE_PATHS, SLICE_IGNORE, MAP_DIR, TEST_IMPACT_ENABLED,
GITHUB_REPOSITORY, GITHUB_EVENT_NAME) so a workflow step stays one command
line; every input also has an explicit flag, which is how the tests drive it.

Safety is one-directional: every case we are not sure about widens to ALL.
The full suite on master is the backstop, so a wrong-but-wide answer costs
seconds and a wrong-but-narrow answer would cost a green PR on a broken tree.

Off switch: TEST_IMPACT_ENABLED=0 (or false) makes `fetch` download nothing and
`select` write ALL, so a full run on a branch is one env var away when a
selection looks wrong.

Staleness: the diff runs from the map's own commit, so whatever master changed
after the map was recorded (a new test, a moved file) is part of the change and
selected like the PR's own edits. Any of the newest trusted maps is therefore
sound; an older one only selects more.

Map schema (JSON):
  {"meta": {"sha": ..., "slice": ..., "version": 1},
   "files": {"app/foo.py": ["tests/unit/test_foo.py::test_a", ...]},
   "test_files": {"tests/unit/test_foo.py": ["tests/unit/test_foo.py::test_a"]}}
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

from lib.github import GitHub, GitHubError, Json, ci_event, field_of, records, text_of
from lib.test_slices import pool_members

MAP_VERSION = 1

# Off a runner, where the slice's selection and its scratch files live,
# relative to the repo root every caller runs from.
LOCAL_SELECTION_DIR = Path("apps/api/.test-impact")
DEFAULT_MAP_DIR = ".test-impact-map"
ARTIFACT_PREFIX = "test-impact-map-"

# Selecting more than this fraction of the suite is not worth the argv risk
# (10k node ids is ~1 MB, near ARG_MAX) nor the bookkeeping: just run it all.
ALL_THRESHOLD = 0.30

# A change to any of these invalidates the map wholesale: fixtures are wired in
# by name, so coverage cannot see which tests depend on which conftest.
GLOBAL_TEST_DEPS = ("conftest.py", "tests/helpers.py", "tests/factories.py")

ALL_MARKER = "ALL"

# Files under apps/api that no test can observe: tooling and prose. Anything
# else that is not app/ or tests/ (pyproject.toml, uv.lock, pytest.ini, the
# Dockerfile, scripts/) still widens to ALL. Measured 2026-08-28: a master
# merge that touched only .pre-commit-config.yaml made all four lanes run
# their full slice (2003 + 7160 + ... tests) for nothing.
INERT_SUFFIXES = (".md", ".mdx", ".rst", ".txt")
INERT_NAMES = frozenset(
    {
        ".pre-commit-config.yaml",
        ".gitignore",
        ".dockerignore",
        ".editorconfig",
        "CLAUDE.md",
        "AGENTS.md",
    }
)
INERT_DIRS = ("docs/",)

# Files anywhere in the repo that decide how pytest runs or what it runs in.
# The workspace lockfile is the ROOT uv.lock (there is no apps/api/uv.lock), the
# interpreter comes from .python-version, and the slice runner / this selector /
# the workflow decide what is collected at all — none of that is visible to
# coverage, so any of it changing invalidates the map wholesale.
#
# The whole of scripts/ci/ counts, not a hand-picked few: EVERY script in there
# shapes the environment the suite runs in — the services it talks to
# (test-services.sh), the parallelism it gets (runner.py parallel), the image digests those pull
# (lib/service-images.sh). Naming individual files meant a change to any of the
# others left the map trusted, and a stale map's answer is a silently narrower
# test run. Widening is cheap; being wrong here is a green PR on a broken tree.
SUITE_CONFIG_NAMES = frozenset(
    {"uv.lock", "pyproject.toml", ".python-version", "pytest.ini", "setup.cfg", "tox.ini"}
)
SUITE_CONFIG_PATHS = frozenset({".github/workflows/ci.yml"})
SUITE_CONFIG_PREFIXES = ("scripts/ci/", ".github/actions/setup-python-test-env/")

TEST_MODULE_PREFIX = "test_"
TEST_MODULE_SUFFIX = "_test.py"


def is_inert(rel: str) -> bool:
    """Return True for a path under apps/api that cannot change any test's outcome."""
    name = rel.rsplit("/", 1)[-1]
    return name in INERT_NAMES or rel.endswith(INERT_SUFFIXES) or rel.startswith(INERT_DIRS)


def is_suite_config(path: str) -> bool:
    """Return True for a repo-relative path that configures the test run itself."""
    name = path.rsplit("/", 1)[-1]
    return (
        name in SUITE_CONFIG_NAMES
        or path in SUITE_CONFIG_PATHS
        or path.startswith(SUITE_CONFIG_PREFIXES)
    )


def is_test_module(rel: str) -> bool:
    """Return True for a file pytest collects tests from (``test_*.py`` / ``*_test.py``)."""
    name = rel.rsplit("/", 1)[-1]
    return (name.startswith(TEST_MODULE_PREFIX) and name.endswith(".py")) or name.endswith(
        TEST_MODULE_SUFFIX
    )


# ── map recording ────────────────────────────────────────────────────────────


def normalise_context(context: str) -> str:
    """``tests/unit/test_foo.py::test_a|run`` -> ``tests/unit/test_foo.py::test_a``.

    coverage.py suffixes the dynamic context with the pytest phase (setup / run
    / teardown). The phase is noise here; a test that touches a file during
    setup is just as impacted as one that touches it in the body.
    """
    return context.split("|", 1)[0]


def normalise_path(path: str) -> str:
    """Normalise a measured filename to a repo-relative POSIX path.

    ``relative_files = true`` in pyproject means coverage already stores
    ``app/foo.py``, but combined data from another checkout can carry an
    absolute path or a ``./`` prefix.
    """
    text = path.replace("\\", "/")
    text = text.removeprefix("./")
    marker = "/apps/api/"
    if marker in text:
        text = text.split(marker, 1)[1]
    return text


def build_map(db_paths: list[str], sha: str, slice_name: str) -> dict[str, Any]:
    from coverage import CoverageData  # imported late: only `record` needs it

    files: dict[str, set[str]] = {}
    test_files: dict[str, set[str]] = {}

    for db_path in db_paths:
        data = CoverageData(basename=db_path)
        data.read()
        for measured in data.measured_files():
            src = normalise_path(measured)
            contexts_by_line = data.contexts_by_lineno(measured)
            for contexts in contexts_by_line.values():
                for raw in contexts:
                    node_id = normalise_context(raw)
                    # The empty context is coverage recorded outside any test
                    # (import time, session fixtures) — it names no test.
                    if not node_id or "::" not in node_id:
                        continue
                    files.setdefault(src, set()).add(node_id)
                    test_file = normalise_path(node_id.split("::", 1)[0])
                    test_files.setdefault(test_file, set()).add(node_id)

    return {
        "meta": {"sha": sha, "slice": slice_name, "version": MAP_VERSION},
        "files": {k: sorted(v) for k, v in sorted(files.items())},
        "test_files": {k: sorted(v) for k, v in sorted(test_files.items())},
    }


def cmd_record(args: argparse.Namespace) -> int:
    payload = build_map(args.coverage_db, args.sha, args.slice)
    Path(args.out).write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    n_tests = len({t for tests in payload["files"].values() for t in tests})
    print(
        f"recorded {len(payload['files'])} source files, "
        f"{len(payload['test_files'])} test files, {n_tests} tests -> {args.out}"
    )
    if n_tests == 0:
        # Almost always means the run was missing --cov-context=test, or ran
        # under COVERAGE_CORE=sysmon (sys.monitoring cannot do dynamic
        # contexts). An empty map is worse than none: it selects nothing.
        print(
            "::warning::test-impact: map has no test contexts — was the run "
            "missing --cov-context=test, or was COVERAGE_CORE=sysmon set?",
            file=sys.stderr,
        )
    return 0


# ── selection ────────────────────────────────────────────────────────────────


def load_maps(paths: list[str]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    files: dict[str, set[str]] = {}
    test_files: dict[str, set[str]] = {}
    for path in paths:
        payload = json.loads(Path(path).read_text())
        for src, tests in payload.get("files", {}).items():
            files.setdefault(src, set()).update(tests)
        for test_file, tests in payload.get("test_files", {}).items():
            test_files.setdefault(test_file, set()).update(tests)
    return (
        {k: sorted(v) for k, v in files.items()},
        {k: sorted(v) for k, v in test_files.items()},
    )


def strip_prefix(path: str, prefix: str = "apps/api/") -> str | None:
    """Repo-relative -> apps/api-relative, or None if the path is outside it.

    Diffs arrive repo-relative (``apps/api/app/foo.py``) but a caller running
    inside apps/api may hand us the already-stripped form; accept both.
    """
    text = path.replace("\\", "/").strip()
    if not text:
        return None
    if text.startswith(prefix):
        return text[len(prefix) :]
    if text.startswith(("app/", "tests/")):
        return text
    return None


class Selection:
    def __init__(self) -> None:
        self.ids: set[str] = set()
        self.reasons: list[str] = []
        self.select_all = False
        self.all_reason = ""

    def widen(self, reason: str) -> None:
        if not self.select_all:
            self.select_all = True
            self.all_reason = reason


def _classify_outside_api(path: str, sel: Selection) -> None:
    """Classify a change outside apps/api: suite config or importable Python widens.

    Any Python outside (libs/shared/py, tools) can be imported by the API;
    coverage only mapped app/**, so the map cannot name its tests.
    """
    if is_suite_config(path):
        sel.widen(f"test-suite config changed: {path}")
    elif path.endswith(".py"):
        sel.widen(f"changed python outside apps/api: {path}")


def _classify_test_path(rel: str, sel: Selection, repo_root: Path) -> None:
    """Classify a change under tests/: run the test module, widen on anything else."""
    if rel.rsplit("/", 1)[-1] in INERT_NAMES:
        return
    if not is_test_module(rel):
        # Snapshots, fixtures, cassettes, helper modules: pytest collects
        # nothing from the path itself, and the map only knows app/**, so
        # the tests that read them cannot be found — widen.
        sel.widen(f"non-test file under tests/ changed: {rel}")
        return
    # Run the whole file: a path is a valid pytest positional arg, and it
    # covers tests added in this diff that no map can know about.
    if (repo_root / rel).exists():
        sel.ids.add(rel)
        sel.reasons.append(f"changed test file {rel}")


def _classify_app_path(
    rel: str, sel: Selection, files: dict[str, list[str]], repo_root: Path
) -> None:
    """Classify a change under app/: the mapped tests, or widen when the map has none."""
    if rel in files:
        sel.ids.update(files[rel])
        sel.reasons.append(f"{rel} covered by {len(files[rel])} tests")
    elif (repo_root / rel).exists():
        sel.widen(f"changed app file not in map (new or uncovered): {rel}")
    # A deleted app file that was never covered impacts nothing.


def _classify_change(
    raw: str, sel: Selection, files: dict[str, list[str]], repo_root: Path
) -> None:
    """Fold one changed path into ``sel`` (widen, add ids, or ignore)."""
    path = raw.replace("\\", "/").strip()
    rel = strip_prefix(path)
    if rel is None:
        _classify_outside_api(path, sel)
    elif any(rel.endswith(dep) or rel == dep for dep in GLOBAL_TEST_DEPS):
        sel.widen(f"shared test fixture changed: {rel}")
    elif rel.startswith("tests/"):
        _classify_test_path(rel, sel, repo_root)
    elif rel.startswith("app/"):
        _classify_app_path(rel, sel, files, repo_root)
    elif not is_inert(rel):
        # apps/api/pyproject.toml, uv.lock, Dockerfile, a script — anything
        # here can move the whole suite.
        sel.widen(f"non-source change under apps/api: {rel}")


@dataclass(frozen=True)
class SliceScope:
    """What ONE slice runs — the three lists are only meaningful together.

    `paths` and `exclude` come from the same slice definition (`SLICE_PATHS`
    and its `--ignore` flags): unit-b's paths are `tests/unit tests/meta` and it
    ignores the directories the other unit slices own, so neither list alone says what
    the slice runs. `always` is the API contract, which every slice runs.
    """

    paths: tuple[str, ...] = ()
    always: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()

    @classmethod
    def of(
        cls,
        paths: list[str] | None = None,
        always: list[str] | None = None,
        exclude: list[str] | None = None,
    ) -> SliceScope:
        return cls(tuple(paths or ()), tuple(always or ()), tuple(exclude or ()))


def select_tests(
    changed: list[str],
    files: dict[str, list[str]],
    test_files: dict[str, list[str]],
    *,
    repo_root: Path,
    scope: SliceScope,
) -> tuple[list[str], str, int, int]:
    """Return (node ids or [ALL_MARKER], reason, n_selected, n_total)."""
    sel = Selection()
    restrict_to, always, excluded = scope.paths, scope.always, scope.exclude

    def _under(path: str, root: str) -> bool:
        return path == root or path.startswith(root.rstrip("/") + "/")

    def in_scope(path: str) -> bool:
        # A slice's paths and its --ignore flags together define what it runs.
        # unit-b's paths are "tests/unit tests/meta" but it ignores the
        # directories the other unit slices own, so without the exclusions it re-ran
        # every file of theirs the diff touched — and counted their tests in
        # its own `total`, which made the 30% ALL_THRESHOLD read against the
        # wrong denominator too.
        if any(_under(path, root) for root in excluded):
            return False
        return not restrict_to or any(_under(path, root) for root in restrict_to)

    total = len({t for f, tests in test_files.items() if in_scope(f) for t in tests})

    for raw in changed:
        _classify_change(raw, sel, files, repo_root)

    if sel.select_all:
        return [ALL_MARKER], sel.all_reason, total, total

    scoped = {i for i in sel.ids if in_scope(i.split("::", 1)[0])}

    # A planned slice lists files, so an always-on directory means its files in this slice.
    always_paths = [
        path
        for root in always
        if (repo_root / root).exists()
        for path in ([root] if in_scope(root) else [p for p in restrict_to if _under(p, root)])
    ]
    # Drop ids already inside an always-on path so pytest is not handed both a
    # directory and node ids under it.
    scoped = {
        i
        for i in scoped
        if not any(i.startswith(a.rstrip("/") + "/") or i == a for a in always_paths)
    }

    estimated = sum(len(test_files.get(i, [i])) if "::" not in i else 1 for i in scoped)
    if total and estimated > total * ALL_THRESHOLD:
        reason = f"selection {estimated} exceeds {int(ALL_THRESHOLD * 100)}% of {total}"
        return [ALL_MARKER], reason, total, total

    node_ids = sorted(scoped) + always_paths
    if not node_ids:
        return [], "no impacted tests", 0, total
    head = sel.reasons[0] if sel.reasons else "always-on paths only"
    extra = f" +{len(sel.reasons) - 1} more" if len(sel.reasons) > 1 else ""
    return node_ids, head + extra, estimated, total


def selection_file(slice_name: str) -> Path:
    """Return the one path `select` writes a slice's selection to and `pytest.sh slice` reads."""
    runner_temp = os.environ.get("RUNNER_TEMP")
    base = Path(runner_temp) / "test-impact" if runner_temp else LOCAL_SELECTION_DIR
    return base / f"selected-{slice_name}.txt"


def map_dir() -> Path:
    """Return where `fetch` lands maps and `select` and `retry-scope` read them.

    Per-job on a runner: the box's workspace persists, and the record step leaves
    each run's own unverified map in the checkout's .test-impact-map.
    """
    override = os.environ.get("MAP_DIR")
    if override:
        return Path(override)
    runner_temp = os.environ.get("RUNNER_TEMP")
    return Path(runner_temp) / "test-impact-map" if runner_temp else Path(DEFAULT_MAP_DIR)


def cmd_selection_path(args: argparse.Namespace) -> int:
    slice_name = args.slice or os.environ.get("SLICE_NAME", "")
    if not slice_name:
        raise SystemExit("selection-path: SLICE_NAME (or --slice) is required")
    print(selection_file(slice_name).resolve())
    return 0


def _parse_ignore(slice_ignore: str) -> list[str]:
    """``--ignore=tests/unit/services --ignore=...`` -> the bare paths.

    SLICE_IGNORE is a pytest flag list, because that is what the slice
    runner needs; the selector needs the same information as plain paths.
    Reading it from the one place the workflow already states it keeps the two
    from drifting — a slice whose exclusions were listed twice would drift.
    """
    return [token.removeprefix("--ignore=") for token in slice_ignore.split() if token.strip()]


def _enabled() -> bool:
    """Read the off switch: an explicit 0/false runs the whole slice, unselected."""
    return os.environ.get("TEST_IMPACT_ENABLED", "1").lower() not in {"0", "false"}


def _emit(slice_name: str, mode: str, summary: str) -> None:
    """Print the one-line verdict and hand it to the job's outputs/summary."""
    label = f"test impact ({slice_name})" if slice_name else "test impact"
    line = f"{label}: {summary}"
    print(line)
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a") as fh:
            fh.write(f"mode={mode}\nsummary={summary}\n")
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a") as fh:
            fh.write(f"{line}\n\n")


# Bounded like changes.sh's base fetch: a stalled connection fails in seconds, not at the job cap.
# Without blobs: naming the files a diff touches reads trees alone.
FETCH = (
    *("-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=20"),
    *("fetch", "--no-tags", "--filter=blob:none"),
)
FETCH_TIMEOUT_S = 60


def _git(*argv: str, timeout: float | None = None) -> str | None:
    """Run git, returning stdout, or None when it fails or times out (caller widens to ALL)."""
    try:
        proc = subprocess.run(
            ["git", *argv], capture_output=True, text=True, check=False, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return None
    return proc.stdout if proc.returncode == 0 else None


def _changed_since_the_maps(map_paths: list[str], scratch: Path) -> list[str] | None:
    """Return every file that differs from what the maps were recorded at, or None when unknowable.

    From the map's commit, not the merge-base: a test master added after the
    map was recorded is in no map, so only a diff that spans it selects it.
    """
    changed: set[str] = set()
    for path in map_paths:
        sha = json.loads(Path(path).read_text()).get("meta", {}).get("sha")
        if not sha:
            return None
        # A runner checkout may predate the map's commit. Never --depth: it marks the
        # box's persistent clone shallow and its later merge-base diffs fail.
        if _git("cat-file", "-e", f"{sha}^{{commit}}") is None and (
            _git(*FETCH, "origin", sha, timeout=FETCH_TIMEOUT_S) is None
            or _git("cat-file", "-e", f"{sha}^{{commit}}") is None
        ):
            return None
        diff = _git("diff", "--name-only", sha, "HEAD")
        if diff is None:
            return None
        changed |= {line for line in diff.splitlines() if line.strip()}
    scratch.write_text("".join(f"{f}\n" for f in sorted(changed)))
    return sorted(changed)


def cmd_select(args: argparse.Namespace) -> int:
    slice_name = args.slice or os.environ.get("SLICE_NAME", "")
    if not slice_name and not (args.out and args.map):
        raise SystemExit("select: SLICE_NAME (or --slice) is required to derive its paths")
    out = Path(args.out) if args.out else selection_file(slice_name)
    out.parent.mkdir(parents=True, exist_ok=True)

    if not _enabled():
        out.write_text(f"{ALL_MARKER}\n")
        value = os.environ.get("TEST_IMPACT_ENABLED")
        _emit(slice_name, "all", f"disabled by TEST_IMPACT_ENABLED={value}, running ALL")
        return 0

    map_paths = _map_paths(slice_name, args.map)
    if not all(Path(p).is_file() for p in map_paths):
        out.write_text(f"{ALL_MARKER}\n")
        _emit(slice_name, "all", f"ran ALL (no map artifact for slice {slice_name} yet)")
        return 0

    if args.changed:
        changed = [line for line in Path(args.changed).read_text().splitlines() if line.strip()]
    else:
        found = _changed_since_the_maps(map_paths, out.parent / "changed-files.txt")
        if found is None:
            out.write_text(f"{ALL_MARKER}\n")
            _emit(slice_name, "all", "ran ALL (the map's commit could not be fetched)")
            print(
                f"::warning::test impact ({slice_name}): the map's commit could not be fetched, "
                "so this slice ran every test instead of the ones the change reaches"
            )
            return 0
        changed = found

    node_ids, reason, n, total = _select_for(changed, map_paths, args)

    out.write_text("".join(f"{i}\n" for i in node_ids))
    if node_ids == [ALL_MARKER]:
        summary = f"selected ALL of {total or 'unknown'} tests ({reason})"
        mode = "all"
    else:
        summary = f"selected {n} of {total} tests ({reason})"
        mode = "selected"
    _emit(slice_name, mode, summary)
    return 0


def _select_for(
    changed: list[str], map_paths: list[str], args: argparse.Namespace
) -> tuple[list[str], str, int, int]:
    """Run `select_tests` over the maps for this slice's scope: the env, unless flags say."""
    files, test_files = load_maps(map_paths)
    if not files:
        return [ALL_MARKER], "no map available", 0, 0
    # tests/contracts is the API contract and always runs; the bridge slice
    # never reaches this command at all (see ci.yml).
    return select_tests(
        changed,
        files,
        test_files,
        repo_root=Path(args.repo_root),
        scope=SliceScope.of(
            paths=args.restrict_to or os.environ.get("SLICE_PATHS", "").split(),
            always=args.always or ["tests/contracts"],
            exclude=args.exclude or _parse_ignore(os.environ.get("SLICE_IGNORE", "")),
        ),
    )


# ── merge-queue retry ────────────────────────────────────────────────────────

# Only the queue: on a PR push a human is there to stabilise a flake, and a
# retry would hide it from the one person who can fix it.
RETRY_EVENT = "merge_group"
# More failures than this is a broken service or tree rather than a flake, and a
# serial retry of all of them could outrun the slice's job cap.
RETRY_MAX_TESTS = 25


def retry_decision(
    failed: list[str], selection: list[str], selection_reason: str
) -> tuple[list[str], str]:
    """Return (tests to retry, why); no tests when any failure may be the diff's doing."""
    if not failed:
        return [], "pytest failed with no failed test recorded (a crash, a timeout or coverage)"
    uncollected = [t for t in failed if "::" not in t]
    if uncollected:
        return [], f"{len(uncollected)} file(s) failed to collect: {', '.join(uncollected)}"
    if len(failed) > RETRY_MAX_TESTS:
        return [], f"{len(failed)} tests failed, over the {RETRY_MAX_TESTS} a retry covers"
    if selection == [ALL_MARKER]:
        return [], f"the diff reaches this whole slice ({selection_reason})"
    reached_files = {i.split("::", 1)[0] for i in selection}
    reached = [t for t in failed if t.split("::", 1)[0] in reached_files]
    if reached:
        return [], f"the diff reaches {len(reached)} failed test(s): {', '.join(reached)}"
    return failed, f"the diff reaches none of the {len(failed)} failed test(s)"


def _failed_tests(lastfailed: Path) -> list[str]:
    """Read pytest's lastfailed cache: the node ids that failed or errored, sorted."""
    if not lastfailed.is_file():
        return []
    return sorted(json.loads(lastfailed.read_text()))


def _retry_selection(
    map_paths: list[str], args: argparse.Namespace, scratch: Path
) -> tuple[list[str], str] | str:
    """Return the diff's selection and its reason, or why the diff's reach is unknown."""
    if not all(Path(p).is_file() for p in map_paths):
        return "no test-impact map landed for this slice, so the diff's reach is unknown"
    if args.changed:
        changed = [line for line in Path(args.changed).read_text().splitlines() if line.strip()]
    else:
        found = _changed_since_the_maps(map_paths, scratch)
        if found is None:
            return "the map's commit could not be fetched, so the diff is unknown"
        changed = found
    selection, reason, _, _ = _select_for(changed, map_paths, args)
    return selection, reason


def cmd_retry_scope(args: argparse.Namespace) -> int:
    slice_name = args.slice or os.environ.get("SLICE_NAME", "")
    if not slice_name:
        raise SystemExit("retry-scope: SLICE_NAME (or --slice) is required")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    label = f"test impact retry ({slice_name})"

    if ci_event() != RETRY_EVENT:
        print(f"{label}: no retry — only a {RETRY_EVENT} run retries")
        return 0
    failed = _failed_tests(Path(args.lastfailed))
    map_paths = _map_paths(slice_name, args.map)
    found = (
        _retry_selection(map_paths, args, out.parent / "retry-changed-files.txt")
        if failed
        else ([], "")
    )
    if isinstance(found, str):
        print(f"{label}: no retry — {found}")
        return 0
    tests, why = retry_decision(failed, *found)
    if not tests:
        print(f"{label}: no retry — {why}")
        return 0
    out.write_text("".join(f"{t}\n" for t in tests))
    print(f"{label}: retrying {len(tests)} test(s) once — {why}")
    return 0


# ── map fetching ─────────────────────────────────────────────────────────────


def cmd_fetch(args: argparse.Namespace) -> int:
    """Download the newest AVAILABLE map artifact for this slice into $MAP_DIR.

    Maps are uploaded as workflow artifacts by every run that is not a PR's (ci.yml
    "Upload test impact map"), not actions/cache: a pull_request run may only
    restore caches written on its own merge ref or on the default branch, so a
    map recorded by a master run was invisible to the PR — measured: four maps
    in the cache, every lane "ran ALL". Artifacts are fetched by run, which any
    job with actions:read may do.

    The trusted runs are tried newest-first and the search stops at the first
    one whose artifact downloads — the listing's newest entry is not always the
    newest run that HAS a map (observed: a stale API page resolving to a
    3-week-old run whose map artifacts were gone turned every PR slice into a
    full run). A run that is the newest overall but missing its map must not
    waste the fetch; the next-newest is a perfectly good map (selection is by
    file, so age within the listing matters only for files that did not exist
    then — and every one of those shapes widens to ALL elsewhere).

    Every failure mode leaves no map, and `select` then runs the whole slice.
    """
    slice_name = args.slice or os.environ.get("SLICE_NAME", "")
    if not slice_name:
        raise SystemExit("fetch: SLICE_NAME (or --slice) is required")
    if not _enabled():
        value = os.environ.get("TEST_IMPACT_ENABLED")
        print(
            f"test impact ({slice_name}): disabled by TEST_IMPACT_ENABLED={value}, "
            "skipping map fetch"
        )
        return 0

    repo = os.environ["GITHUB_REPOSITORY"]
    target_dir = map_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    artifacts = _map_artifacts(slice_name)
    # A map an earlier job left is no answer: only one this fetch lands is read.
    _drop_maps(artifacts, target_dir)

    try:
        runs = _trusted_runs(repo)
    except GitHubError as err:
        print(
            f"::warning::test impact ({slice_name}): the trusted master runs are unreadable "
            f"({err}); running the whole slice"
        )
        return 0
    if not runs:
        print(f"test impact ({slice_name}): no trusted master run with a map yet")
        return 0
    for run_id, created in runs:
        if all(_download_map(repo, artifact, run_id, target_dir) for artifact in artifacts):
            print(f"test impact ({slice_name}): map from run {run_id} ({created})")
            return 0
        _drop_maps(artifacts, target_dir)
    newest_run_id = runs[0][0]
    print(
        f"::warning::test impact ({slice_name}): no {' + '.join(artifacts)} in any of the "
        f"{len(runs)} newest trusted master runs (newest {newest_run_id}); "
        "running the whole slice"
    )
    return 0


# Where a map is recorded: master pushes, and the merge queue, which runs every
# slice whole on the SHA master then fast-forwards to (a verified master push
# records none of its own). The queue is GitHub's merge_group or a push to a
# gitea-mq branch; ci.yml runs on a push to no other branch. None runs a fork's
# workflow file.
TRUSTED_RUN_QUERIES = (
    "event=push&status=success",
    "event=merge_group&status=success",
)
TRUSTED_EVENTS = frozenset({"push", "merge_group"})
TRUSTED_PUSH_BRANCH = "master"
QUEUE_BRANCH_PREFIX = "gitea-mq/"


def _trusted_push_branch(run: Json) -> bool:
    branch = run.get("head_branch")
    return isinstance(branch, str) and (
        branch == TRUSTED_PUSH_BRANCH or branch.startswith(QUEUE_BRANCH_PREFIX)
    )


def _trusted_runs(repo: str) -> list[tuple[int, str]]:
    """Successful master-push and merge-queue runs of ci.yml, newest first.

    Resolved by RUN, never by the artifact's head_branch: a fork can name a branch
    master, and its pull_request run executes its own workflow file. Each run's own
    event and head repository are re-checked, because query parameters are a filter,
    not a guarantee. Callers walk the list until one run's map downloads.
    """
    gh = GitHub.from_env()
    runs: dict[int, str] = {}
    for query in TRUSTED_RUN_QUERIES:
        listing = gh.get(f"repos/{repo}/actions/workflows/ci.yml/runs?{query}&per_page=20")
        for run in records(listing, "workflow_runs"):
            head_repo = run.get("head_repository")
            if run.get("event") not in TRUSTED_EVENTS:
                continue
            if run.get("event") == "push" and not _trusted_push_branch(run):
                continue
            if not isinstance(head_repo, dict) or head_repo.get("full_name") != repo:
                continue
            runs[field_of(run, "id", int)] = text_of(run, "created_at")
    return sorted(runs.items(), key=lambda run: run[1], reverse=True)


def _map_artifacts(slice_name: str) -> list[str]:
    """Return the maps a slice reads: its whole pool's, since tests move between pool slices."""
    return [f"{ARTIFACT_PREFIX}{member}" for member in pool_members(slice_name)]


def _map_paths(slice_name: str, given: list[str] | None) -> list[str]:
    return given or [str(map_dir() / f"{name}.json") for name in _map_artifacts(slice_name)]


def _drop_maps(artifacts: list[str], target_dir: Path) -> None:
    for artifact in artifacts:
        (target_dir / f"{artifact}.json").unlink(missing_ok=True)


def _download_map(repo: str, artifact: str, run_id: int, target_dir: Path) -> bool:
    """Try to land <artifact>.json from ``run_id`` into ``target_dir``.

    Returns True when the artifact downloaded to a non-empty file. A missing
    or empty artifact is NOT an error — the caller walks the next-newest
    trusted run, and only if none lands does the slice fall back to ALL.
    """
    proc = subprocess.run(
        [
            "gh",
            "run",
            "download",
            str(run_id),
            "--repo",
            repo,
            "--name",
            artifact,
            "--dir",
            str(target_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    landed = target_dir / f"{artifact}.json"
    if proc.returncode == 0 and landed.is_file() and landed.stat().st_size > 0:
        return True
    landed.unlink(missing_ok=True)
    return False


# ── cli ──────────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    rec = sub.add_parser("record", help="coverage DB -> impact map")
    rec.add_argument("--coverage-db", action="append", required=True)
    rec.add_argument("--out", required=True)
    rec.add_argument("--sha", default=os.environ.get("GITHUB_SHA", ""))
    rec.add_argument("--slice", default="")
    rec.set_defaults(func=cmd_record)

    fetch = sub.add_parser("fetch", help="download this slice's newest map artifact")
    fetch.add_argument("--slice", default="", help="defaults to $SLICE_NAME")
    fetch.set_defaults(func=cmd_fetch)

    # Every input defaults from the environment so the workflow step is one
    # command line; the flags exist so the tests can drive it hermetically.
    scope = argparse.ArgumentParser(add_help=False)
    scope.add_argument("--slice", default="", help="defaults to $SLICE_NAME")
    scope.add_argument("--map", action="append", help="defaults to the map dir's <artifact>.json")
    scope.add_argument("--changed", help="defaults to the diff from the map's commit")
    scope.add_argument("--repo-root", default="apps/api", help="for existence checks")
    scope.add_argument(
        "--restrict-to",
        action="append",
        default=[],
        help="only emit ids under these paths (one slice's share of the suite)",
    )
    scope.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="paths this slice does NOT run; defaults to $SLICE_IGNORE",
    )
    scope.add_argument(
        "--always",
        action="append",
        default=[],
        help="paths that always run, e.g. tests/contracts",
    )

    sel = sub.add_parser("select", parents=[scope], help="impact map + diff -> node ids")
    sel.add_argument("--out", help="defaults to the path `selection-path` prints")
    sel.set_defaults(func=cmd_select)

    retry = sub.add_parser(
        "retry-scope", parents=[scope], help="the queue's failed tests the diff cannot reach"
    )
    retry.add_argument("--lastfailed", required=True, help="pytest's v/cache/lastfailed")
    retry.add_argument("--out", required=True, help="written only when a retry is allowed")
    retry.set_defaults(func=cmd_retry_scope)

    path = sub.add_parser("selection-path", help="where select writes this slice's selection")
    path.add_argument("--slice", default="", help="defaults to $SLICE_NAME")
    path.set_defaults(func=cmd_selection_path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
