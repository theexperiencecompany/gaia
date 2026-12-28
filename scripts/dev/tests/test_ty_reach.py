"""scripts/dev/ty_reach.py: the files ty is handed for a commit and for a branch."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "dev"))
from ty_reach import shows_a_change  # the path insert above must precede this import

A = "apps/api/app/a.py"
B = "apps/api/app/b.py"
C = "apps/api/app/pkg/c.py"
OTHER = "apps/api/app/other.py"
SOURCES = {
    A: 'def load(key: str) -> int:\n    """Load."""\n    value = 1\n    return value\n',
    B: "from app.a import load\n\nLOADED = load('x')\n",
    C: "from .. import b\n\nprint(b.LOADED)\n",
    OTHER: "import json\n",
}
BODY_EDIT = SOURCES[A].replace("value = 1", "value = 2")
SIGNATURE_EDIT = SOURCES[A].replace("key: str", "key: bytes")


def _git(repo: Path, *args: str) -> str:
    identity = ("-c", "user.email=t@t", "-c", "user.name=t")
    return subprocess.run(
        ["git", *identity, *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Return a checkout holding the script and a small app, with a ty that prints what it is handed."""
    root = tmp_path / "repo"
    for name in ("scripts/dev/ty_reach.py", "tools/lints/_file_facts.py", "scripts/ci/changes.sh"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / name, root / name)
    shutil.copytree(REPO_ROOT / "scripts/ci/lib", root / "scripts/ci/lib")
    for name, source in SOURCES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(source)
    _git(root, "init", "-q", "-b", "master")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    ty = tmp_path / "bin" / "ty"
    ty.parent.mkdir()
    ty.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    ty.chmod(0o755)
    return root


def _handed(repo: Path, *args: str, cwd: str = ".", **env: str) -> list[str]:
    """Run the script and return the paths ty got."""
    kept = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ACTIONS", "TASK_FILES_PATH")}
    run = subprocess.run(
        [sys.executable, str(repo / "scripts/dev/ty_reach.py"), *args],
        cwd=repo / cwd,
        env={
            **kept,
            "PATH": f"{repo.parent / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "GAIA_LINT_CACHE": str(repo.parent / "cache"),
            **env,
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in run.stdout.splitlines() if line.startswith("apps/api")]


@pytest.mark.parametrize(
    ("edited", "expected"),
    [
        pytest.param(BODY_EDIT, [A], id="inside-a-typed-function"),
        pytest.param(SIGNATURE_EDIT, [A, B], id="a-signature"),
        pytest.param(BODY_EDIT.replace(" -> int", ""), [A, B], id="an-inferred-return"),
        pytest.param(SOURCES[A] + "load = str\n", [A, B], id="a-name-bound-again"),
        pytest.param("import json\n" + SOURCES[A] + "def new(): ...\n", [A], id="new-names"),
    ],
)
def test_a_commit_checks_direct_importers_only_when_what_they_see_changed(
    repo: Path, edited: str, expected: list[str]
) -> None:
    (repo / A).write_text(edited)
    assert _handed(repo, "commit", "app/a.py", cwd="apps/api") == expected


def test_a_commit_checks_what_imports_a_new_file(repo: Path) -> None:
    (repo / "apps/api/app/new.py").write_text("def f() -> int:\n    x = 1\n    return x\n")
    (repo / OTHER).write_text("from app import new\n")
    assert _handed(repo, "commit", "apps/api/app/new.py") == ["apps/api/app/new.py", OTHER]


def test_a_new_name_reaches_the_file_that_imports_every_name(repo: Path) -> None:
    (repo / OTHER).write_text("from app.a import *\n")
    (repo / A).write_text(SOURCES[A] + "def new(): ...\n")
    assert _handed(repo, "commit", A) == [A, B, OTHER]


def test_a_commit_that_deletes_a_file_checks_the_whole_api(repo: Path) -> None:
    _git(repo, "rm", "-q", OTHER)
    (repo / A).write_text(BODY_EDIT)
    assert _handed(repo, "commit", A) == ["apps/api"]


def test_a_commit_that_moves_a_file_checks_the_whole_api(repo: Path) -> None:
    """Git reports a move as a rename, not a deletion, and its importers still name the old file."""
    _git(repo, "mv", OTHER, "apps/api/app/moved.py")
    assert _handed(repo, "commit", "apps/api/app/moved.py") == ["apps/api"]


def test_a_package_that_binds_a_submodules_name_reaches_who_imports_the_submodule(
    repo: Path,
) -> None:
    """`from app.pkg import c` was the module; now it is whatever __init__.py binds."""
    package = "apps/api/app/pkg/__init__.py"
    (repo / package).write_text("import json\n")
    (repo / OTHER).write_text("from app.pkg import c\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "a package")
    (repo / package).write_text("import json\n\n\ndef c() -> int:\n    return 1\n")
    assert _handed(repo, "commit", package) == [OTHER, package]


def test_no_file_is_refused() -> None:
    script = str(REPO_ROOT / "scripts/dev/ty_reach.py")
    run = subprocess.run(
        [sys.executable, script, "commit"], capture_output=True, text=True, check=False
    )
    assert run.returncode == 1
    assert "name the staged files" in run.stderr


def _branch(repo: Path, files: list[str] | str, **env: str) -> list[str]:
    handed = repo.parent / "task-files.json"
    handed.write_text(json.dumps({"api:type-check": files}))
    base = _git(repo, "rev-parse", "HEAD")
    return _handed(repo, "change", TASK_FILES_PATH=str(handed), GAIA_PR_BASE=base, **env)


def test_a_branch_checks_everything_a_changed_interface_reaches(repo: Path) -> None:
    """c.py never imports a.py: what it reads of b.py is inferred from it."""
    (repo / A).write_text(SIGNATURE_EDIT)
    assert _branch(repo, [A]) == [A, B, C]


def test_a_branch_that_only_edits_a_body_checks_that_file(repo: Path) -> None:
    (repo / A).write_text(BODY_EDIT)
    assert _branch(repo, [A]) == [A]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param("__FULL__", id="a-config-changed"),
        pytest.param([A, "apps/api/app/gone.py"], id="a-file-is-gone"),
        pytest.param([A, "libs/shared/py/x.py"], id="a-library-changed"),
        pytest.param([], id="no-file-named"),
    ],
)
def test_a_branch_it_cannot_scope_checks_the_whole_api(repo: Path, files: list[str] | str) -> None:
    assert _branch(repo, files) == ["apps/api"]


def test_ci_checks_the_whole_api(repo: Path) -> None:
    assert _branch(repo, [A], GITHUB_ACTIONS="true") == ["apps/api"]
    assert _handed(repo, "change") == ["apps/api"]


@pytest.mark.parametrize(
    "kept",
    [
        pytest.param("class K:\n def f(self) -> None:\n  x = 1\n  self.a = {}\n", id="attribute"),
        pytest.param("async def f() -> object:\n x = {}\n yield x\n", id="generator"),
        pytest.param("class P:\n def f(self) -> int: {}\n", id="protocol-member"),
        pytest.param("def f():\n x = 1\n return {}\n", id="no-return-type"),
    ],
)
def test_a_body_ty_reads_from_outside_is_part_of_the_interface(kept: str) -> None:
    assert shows_a_change(kept.replace("{}", "1"), kept.replace("{}", "2"))


@pytest.mark.parametrize(
    "added",
    [
        pytest.param("def int(): ...\n", id="shadows-a-builtin-it-uses"),
        pytest.param("from json import *\n", id="star-import"),
        pytest.param("if True:\n    def new(): ...\n", id="not-a-plain-binding"),
        pytest.param("@overload\ndef load(key: bytes) -> str: ...\n", id="an-overload"),
    ],
)
def test_an_added_statement_that_can_change_an_old_name_shows(added: str) -> None:
    assert shows_a_change(SOURCES[A], SOURCES[A] + added)


def test_a_method_added_to_a_class_shows() -> None:
    before = "class K:\n    def f(self) -> None: ...\n"
    assert shows_a_change(before, before + "    def g(self) -> None: ...\n")


def test_an_assignment_that_also_binds_an_old_name_shows() -> None:
    assert shows_a_change("value = 1\n", 'value = 1\nnew = (value := "changed")\n')


@pytest.mark.parametrize(
    ("caller", "source"),
    [("apps/api/app/pkg/caller.py", "."), ("apps/api/app/pkg/deep/caller.py", "..")],
)
def test_a_relative_star_import_takes_a_packages_new_name(
    repo: Path, caller: str, source: str
) -> None:
    package = "apps/api/app/pkg/__init__.py"
    (repo / caller).parent.mkdir(exist_ok=True)
    (repo / package).write_text("import json\n")
    (repo / caller).write_text(f"from {source} import *\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "a package")
    (repo / package).write_text("import json\n\n\ndef new() -> int:\n    return 1\n")
    assert _handed(repo, "commit", package) == sorted([package, caller])


def test_a_git_command_that_fails_stops_the_check(repo: Path) -> None:
    """No file list is not an empty one: the importers were left out and the commit passed."""
    (repo / A).write_text(SIGNATURE_EDIT)
    real = shutil.which("git")
    broken = repo.parent / "bin" / "git"
    broken.write_text(f'#!/bin/sh\n[ "$1" = ls-files ] && exit 128\nexec {real} "$@"\n')
    broken.chmod(0o755)
    with pytest.raises(subprocess.CalledProcessError):
        _handed(repo, "commit", A)
