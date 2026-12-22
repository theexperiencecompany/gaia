"""Every module that declares a Postgres table is listed in app/db/tables/__init__.py TABLE_MODULES.

app.db.tables.metadata is the schema Alembic autogenerates from, schema_parity compares and the
contract suite truncates. Its tables are registered by importing their modules, and TABLE_MODULES
is that import list: a table module missing from it is missing from metadata, so its migration is
never generated and every gate that walks metadata skips it without a word.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _common import Violation, app_relative

RULE = "table-registry"
WHY = "a table module missing from TABLE_MODULES is missing from metadata, so Alembic and every schema gate skip it"
DOC = "tools/lints/README.md#table-registry"

REGISTRY = "db/tables/__init__.py"
_REGISTRY_NAME = "TABLE_MODULES"


def _module_name(app_rel: str) -> str:
    return "app." + app_rel.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def _registered_modules(tree: ast.Module) -> set[str]:
    """Return the dotted modules TABLE_MODULES names, resolved through the file's imports."""
    imported: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                imported[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == _REGISTRY_NAME for t in node.targets)
            and isinstance(node.value, ast.Tuple | ast.List)
        ):
            return {
                imported.get(element.id, element.id)
                for element in node.value.elts
                if isinstance(element, ast.Name)
            }
    raise ValueError(f"app/{REGISTRY} has no {_REGISTRY_NAME} tuple")


def _first_table_line(tree: ast.Module) -> int | None:
    """Line of the module's first class with a __tablename__, or of a module-level Table(...)."""
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for statement in node.body:
                targets = (
                    statement.targets
                    if isinstance(statement, ast.Assign)
                    else [statement.target]
                    if isinstance(statement, ast.AnnAssign)
                    else []
                )
                if any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in targets):
                    return node.lineno
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            func = node.value.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name == "Table":
                return node.lineno
    return None


def check(files: list[Path]) -> list[Violation]:
    """Flag table-declaring modules under app/ that their app's TABLE_MODULES does not list."""
    registries: dict[Path, set[str]] = {}
    violations: list[Violation] = []
    for path in files:
        app_rel = app_relative(path)
        if app_rel is None or app_rel == REGISTRY:
            continue
        line = _first_table_line(ast.parse(path.read_text(encoding="utf-8")))
        if line is None:
            continue
        registry = Path(path.as_posix().removesuffix(app_rel)) / REGISTRY
        if not registry.is_file():
            continue
        if registry not in registries:
            registries[registry] = _registered_modules(
                ast.parse(registry.read_text(encoding="utf-8"))
            )
        module = _module_name(app_rel)
        if module not in registries[registry]:
            violations.append(
                Violation(
                    path=path,
                    line=line,
                    detail=f"{module} declares a table but is not in {_REGISTRY_NAME}",
                    fix=f"import {module} in app/{REGISTRY} and add it to {_REGISTRY_NAME}",
                )
            )
    return violations
