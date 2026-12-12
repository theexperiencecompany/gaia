"""Every module under an app root parsed once per run, for the rules that read the whole app."""

import ast
from functools import cache
from pathlib import Path

_SKIPPED_DIRS = frozenset({"__pycache__", "migrations"})


@cache
def parse_app(app_root: Path) -> dict[Path, ast.Module]:
    """Return each app module's syntax tree by path, in path order; migrations are not app code."""
    return {
        path: ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for path in sorted(app_root.rglob("*.py"))
        if _SKIPPED_DIRS.isdisjoint(path.relative_to(app_root).parts)
    }
