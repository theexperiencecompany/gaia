"""A prek hook that regenerates a check's output watches exactly the files that check's nx task reads.

prek needs a literal `files:` regex, so the hook carries a copy of what nx
knows. A file the hook misses commits a stale artifact that CI then fails; a
file only the hook sees regenerates for nothing.
"""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re
import shlex
import subprocess

from lib import nx_affected
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
PRE_COMMIT = REPO_ROOT / ".pre-commit-config.yaml"
# The hooks that regenerate a check's artifact or run the check early, and that check's task.
HOOK_TASKS = {
    "analytics-types": "ci:analytics-catalog",
    "openui-prompts": "ci:openui-prompts",
    "plr-complexity": "ci:plr-complexity",
}
# Every check reads the CI harness (nx.json's ciHarness); a hook has no reason to.
HARNESS_PATTERNS = {
    p.removeprefix("{workspaceRoot}/")
    for p in json.loads((REPO_ROOT / "nx.json").read_text())["namedInputs"]["ciHarness"]
}
# nx makes these an input of every task; no lane regex names them.
NX_IMPLICIT_INPUTS = {".gitignore", ".nxignore", "nx.json", "tsconfig.base.json", "tsconfig.json"}


def _git_files(*args: str) -> set[str]:
    out = subprocess.run(
        ["git", "ls-files", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout
    return set(out.splitlines())


def _tracked_files() -> list[str]:
    seen_by_nx = _git_files() - _git_files("-c", "-i", "--exclude-from=.nxignore")
    return sorted(f for f in seen_by_nx if (REPO_ROOT / f).is_file())


@pytest.fixture(scope="module")
def tracked() -> list[str]:
    return _tracked_files()


# Pass files in comma-separated chunks so pnpm exec never hits V8 stack limits or ARG_MAX.
EXPLAIN_CHUNK_SIZE = 2000


@pytest.fixture(scope="module")
def nx_reasons(tracked: list[str]) -> dict[str, list[dict[str, str]]]:
    targets = sorted({task.split(":", 1)[1] for task in HOOK_TASKS.values()})
    merged: dict[str, list[dict[str, str]]] = defaultdict(list)
    for start in range(0, len(tracked), EXPLAIN_CHUNK_SIZE):
        chunk = tracked[start : start + EXPLAIN_CHUNK_SIZE]
        for task, reasons in nx_affected.explain(targets, ["--files", ",".join(chunk)]).items():
            merged[task].extend(reasons)
    return dict(merged)


def _input_files(reasons: list[dict[str, str]], *, harness: bool) -> set[str]:
    return {
        r["file"]
        for r in reasons
        if r["kind"] == "input-file" and (r.get("pattern") in HARNESS_PATTERNS) is harness
    }


@pytest.fixture(scope="module")
def nx_files(nx_reasons: dict[str, list[dict[str, str]]]) -> dict[str, set[str]]:
    files: dict[str, set[str]] = defaultdict(set)
    for task, reasons in nx_reasons.items():
        files[task] |= _input_files(reasons, harness=False) - NX_IMPLICIT_INPUTS
    return files


@pytest.fixture(scope="module")
def harness_files(nx_reasons: dict[str, list[dict[str, str]]]) -> dict[str, set[str]]:
    """Files nx credits to a task's CI harness input: no hook watches them, so neither side counts them."""
    return {task: _input_files(reasons, harness=True) for task, reasons in nx_reasons.items()}


def _hook_files(hook_id: str) -> str:
    config = yaml.safe_load(PRE_COMMIT.read_text(encoding="utf-8"))
    (hook,) = [h for repo in config["repos"] for h in repo.get("hooks", []) if h["id"] == hook_id]
    return str(hook["files"])


@pytest.mark.parametrize(("hook_id", "task"), sorted(HOOK_TASKS.items()))
def test_hook_watches_what_the_check_reads(
    hook_id: str,
    task: str,
    tracked: list[str],
    nx_files: dict[str, set[str]],
    harness_files: dict[str, set[str]],
) -> None:
    files = re.compile(_hook_files(hook_id))
    by_hook = {f for f in tracked if files.search(f)} - NX_IMPLICIT_INPUTS - harness_files[task]
    assert sorted(by_hook - nx_files[task]) == [], f"only the {hook_id} hook selects these"
    assert sorted(nx_files[task] - by_hook) == [], (
        f"only {task}'s inputs select these; add them to the hook"
    )


def test_the_plr_complexity_hook_runs_ci_script_on_the_pinned_interpreter() -> None:
    """The early complexity gate runs CI's own script on the pinned interpreter."""
    config = yaml.safe_load(PRE_COMMIT.read_text(encoding="utf-8"))
    (hook,) = [
        h for repo in config["repos"] for h in repo.get("hooks", []) if h["id"] == "plr-complexity"
    ]
    target = json.loads((REPO_ROOT / "tools" / "ci" / "project.json").read_text())["targets"][
        "plr-complexity"
    ]
    interpreter, *ci_args = shlex.split(target["options"]["command"])
    assert interpreter == "python3"
    assert shlex.split(hook["entry"]) == [
        "mise",
        "exec",
        "--",
        "uv",
        "run",
        "--no-project",
        "--isolated",
        "python",
        *ci_args,
    ], "the hook runs CI's script and args on the pinned interpreter, not PATH's python3"
    assert hook["pass_filenames"] is False


# Directories an install creates; a fresh worktree has none of them yet.
INSTALL_DIRS = (".venv", "node_modules")


def _all_hooks() -> list[tuple[str, dict[str, object]]]:
    configs = [PRE_COMMIT, *sorted(REPO_ROOT.glob("apps/*/.pre-commit-config.yaml"))]
    return [
        (f"{config.relative_to(REPO_ROOT)}:{hook['id']}", hook)
        for config in configs
        for repo in yaml.safe_load(config.read_text(encoding="utf-8"))["repos"]
        for hook in repo.get("hooks", [])
    ]


@pytest.mark.parametrize(("name", "hook"), [pytest.param(*h, id=h[0]) for h in _all_hooks()])
def test_no_hook_runs_a_program_out_of_an_install_directory(
    name: str, hook: dict[str, object]
) -> None:
    """Regression: `../../.venv/bin/python` hooks died with a bare ENOENT in a fresh worktree."""
    program = shlex.split(str(hook.get("entry", "")))[:1]
    assert not [part for part in Path(*program).parts if part in INSTALL_DIRS], (
        f"{name} runs {program[0]}: use `uv run` (Python) or `pnpm exec` (Node) instead"
    )


@pytest.mark.parametrize(("name", "hook"), [pytest.param(*h, id=h[0]) for h in _all_hooks()])
def test_no_hook_runs_a_check_that_gates_nothing(name: str, hook: dict[str, object]) -> None:
    """Regression: the import-cost report took 125 s of a commit and could not fail it."""
    assert "--report" not in shlex.split(str(hook.get("entry", ""))), name
