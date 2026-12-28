"""Only the storage package knows where the workspace volume is on the host.

WorkspacePath (``app/services/storage/workspace_path.py``) is the one way to a file in a
user's workspace, and it keeps every path inside that user's folder. This rule keeps other
modules from building a host path beside it:

1. the volume's place (``JUICEFS_HOST_MOUNT_PATH``, ``_mount_root``, ``_require_mount``)
   is named only by the modules in ``MAY_NAME``;
2. a ``WorkspacePath`` is made only by ``juicefs.py``, from a checked user id. Everybody
   else joins to one they were given.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

from _common import Violation, app_relative, parse_module, walk

RULE = "workspace-boundary"
WHY = "workspace paths are opened in one place, which keeps each inside its user's folder"
DOC = "tools/lints/README.md#workspace-boundary"

_STORAGE = "services/storage/"
#: What names the volume's place -> the modules (or packages, ending in "/") that may.
MAY_NAME: dict[str, tuple[str, ...]] = {
    "JUICEFS_HOST_MOUNT_PATH": (
        "config/settings.py",
        _STORAGE,
        # Its done-marker lies beside the users' folders, not in one.
        "services/sandbox/legacy_workspace_migration.py",
    ),
    "_mount_root": (_STORAGE,),
    "_require_mount": (_STORAGE,),
}
MAKER = f"{_STORAGE}juicefs.py"
_FIX = (
    "take a WorkspacePath from app.services.storage (user_workspace_path, session_root, "
    "workspace_file) and join to it"
)


def _names(node: ast.AST) -> Iterator[tuple[str, int]]:
    if isinstance(node, ast.Name):
        yield node.id, node.lineno
    elif isinstance(node, ast.Attribute):
        yield node.attr, node.lineno
    elif isinstance(node, ast.ImportFrom):
        yield from ((alias.name, node.lineno) for alias in node.names)


def _hits(tree: ast.Module, app_rel: str) -> Iterator[tuple[int, str]]:
    for node in walk(tree):
        for name, line in _names(node):
            if name in MAY_NAME and not app_rel.startswith(MAY_NAME[name]):
                yield line, f"names the workspace volume's place ({name})"
        if isinstance(node, ast.Call) and app_rel != MAKER:
            for name, line in _names(node.func):
                if name == "WorkspacePath":
                    yield line, "makes a WorkspacePath from a host path"


def check(files: list[Path]) -> list[Violation]:
    """Flag host paths into the workspace volume built outside its owners."""
    violations: list[Violation] = []
    for path in files:
        app_rel = app_relative(path)
        if app_rel is None or app_rel == f"{_STORAGE}workspace_path.py":
            continue
        violations.extend(
            Violation(path=path, line=line, detail=detail, fix=_FIX)
            for line, detail in _hits(parse_module(path), app_rel)
        )
    return violations
