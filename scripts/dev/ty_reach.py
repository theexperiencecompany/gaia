#!/usr/bin/env python3
"""Type-check the API files a change can break, instead of all of them.

The whole API takes ty 1.5 GB and 50 s of CPU. ty's answer for a file depends on that file and
on what the modules it imports, directly or not, show the outside: their module and class
bodies and their functions' signatures. So a file whose interface did not change can break only
itself, and most edits are inside functions that declare what they return (interface()).

    ty_reach.py commit <staged .py file>...   the commit hook: the files, and what imports one
                                              directly when its interface changed since HEAD
    ty_reach.py change                        api:type-check: the files `mise ci:local` handed it,
                                              and all that reaches a changed interface since the
                                              merge-base; the whole API in CI or without them
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import cast, override

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "lints"))
from _file_facts import Extraction, file_facts

API = "apps/api"
TASK = "api:type-check"
TY = ("ty", "check", "--output-format", "concise", "--force-exclude")
FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


def _body_shows(node: FunctionNode) -> bool:
    """Whether ty reads this function's body to type its callers or its class."""
    body = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
    # An empty body marks an abstract or protocol member; an inferred return type is the body.
    if node.returns is None or len(body) < 2:
        return True
    return any(
        # self.x = ... declares an attribute, and a yield makes the call return a generator.
        (isinstance(inner, ast.Attribute) and isinstance(inner.ctx, ast.Store))
        or isinstance(inner, ast.Global | ast.Yield | ast.YieldFrom)
        for statement in body
        for inner in ast.walk(statement)
    )


class _HideBodies(ast.NodeTransformer):
    def _function(self, node: FunctionNode) -> ast.AST:
        if not _body_shows(node):
            node.body = [ast.Pass()]
        return node

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return self._function(node)

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return self._function(node)


def interface(source: str) -> str:
    """Digest what another file's types can depend on: all of it but the bodies of typed functions."""
    shown = _HideBodies().visit(ast.parse(source))
    return hashlib.sha256(ast.dump(shown).encode()).hexdigest()


def module_name(path: str) -> str:
    """Return the dotted name the API's code imports the file under."""
    parts = Path(path).relative_to(API).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imports(path: Path) -> list[str]:
    """Return every module the file's imports can name."""
    package = module_name(path.relative_to(ROOT).as_posix()).split(".")
    if path.name != "__init__.py":
        package = package[:-1]
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                names |= {".".join(parts[:end]) for end in range(1, len(parts) + 1)}
        elif isinstance(node, ast.ImportFrom):
            above = package[: len(package) - node.level + 1] if node.level else []
            source = ".".join([*above, node.module] if node.module else above)
            names |= {source, *(f"{source}.{alias.name}" for alias in node.names)}
    return sorted(names)


def importers(imports: dict[str, list[str]]) -> dict[str, set[str]]:
    """Return each API file with the files that import it directly."""
    named = {module_name(path): path for path in imports}
    found: dict[str, set[str]] = {}
    for path, modules in imports.items():
        for module in modules:
            if (imported := named.get(module)) is not None:
                found.setdefault(imported, set()).add(path)
    return found


def reached(changed: Iterable[str], graph: dict[str, set[str]], *, direct: bool) -> set[str]:
    """Return what imports a changed file: directly, or through any number of others."""
    found: set[str] = set()
    pending = list(changed)
    while pending:
        path = pending.pop()
        if path not in graph:
            continue
        new = graph[path] - found
        found.update(new)
        if not direct:
            pending.extend(new)
    return found


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )


def _shows_a_change(path: str, base: str) -> bool:
    """Whether other code may now see the file differently; a new file counts."""
    before = _git("show", f"{base}:{path}")
    now = (ROOT / path).read_text(encoding="utf-8")
    return before.returncode != 0 or interface(before.stdout) != interface(now)


def targets(files: set[str], base: str, *, direct: bool) -> list[str]:
    """Return the files to check for these changed ones, sorted."""
    changed = [path for path in files if _shows_a_change(path, base)]
    if not changed:
        return sorted(files)
    tracked = _git("ls-files", "-co", "--exclude-standard", "--", f"{API}/*.py").stdout.splitlines()
    imports = file_facts(
        Extraction("api-imports", _imports, sources=Path(__file__).resolve().parent),
        [ROOT / path for path in tracked if (ROOT / path).is_file()],
        ROOT,
        workers=min(os.cpu_count() or 1, 4),
    )
    graph = importers({path.relative_to(ROOT).as_posix(): names for path, names in imports.items()})
    return sorted(files | reached(changed, graph, direct=direct))


def _commit_targets(argv: list[str]) -> list[str]:
    if not argv:
        raise SystemExit("ty_reach.py commit: name the staged files; with none, ty checks all")
    staged = {Path(arg).resolve().relative_to(ROOT).as_posix() for arg in argv}
    if _git("diff", "--cached", "--name-only", "--diff-filter=D", "--", f"{API}/*.py").stdout:
        # Nothing left says who imported a deleted file.
        return [API]
    return targets(staged, "HEAD", direct=True)


def _change_targets() -> list[str]:
    handed = os.environ.get("TASK_FILES_PATH")
    if not handed or os.environ.get("GITHUB_ACTIONS"):
        return [API]
    scoped = cast("dict[str, str | list[str]]", json.loads(Path(handed).read_text()))
    files = scoped.get(TASK, "")
    # A config or a library changed (nx_affected.FULL_SCAN), a file is gone, or none is named:
    # handed no path, ty would check the whole repo.
    if (
        isinstance(files, str)
        or not files
        or not all(path.startswith(f"{API}/") and (ROOT / path).is_file() for path in files)
    ):
        return [API]
    base = subprocess.run(
        ["bash", "scripts/ci/changes.sh", "base-rev"],
        cwd=ROOT, stdout=subprocess.PIPE, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    return targets(set(files), _git("merge-base", base, "HEAD").stdout.strip(), direct=False)


def main(argv: list[str]) -> None:
    """Replace this process with ty on the files the change reaches."""
    match argv:
        case ["commit", *files]:
            paths = _commit_targets(files)
        case ["change"]:
            paths = _change_targets()
        case _:
            raise SystemExit(f"usage:\n{__doc__}")
    print(f"ty: {'the whole API' if paths == [API] else f'{len(paths)} file(s)'}", flush=True)
    os.chdir(ROOT)
    os.execvp(TY[0], [*TY, *paths])


if __name__ == "__main__":
    main(sys.argv[1:])
