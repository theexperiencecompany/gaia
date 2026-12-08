"""One parsed view of the whole app tree, shared by the cross-file rules.

The dead-column, repository-mapping and dead-field rules each answer a question about the
whole app (who reads this column, which model maps to which table), so they read the tree from
disk instead of from the file list the runner hands them; the list only says where to report.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from functools import cache
import json
from pathlib import Path

from _common import app_relative

_SKIP_SEGMENTS = ("/migrations/", "/__pycache__/")
_TABLES_DIR = "db/tables/"
_MODELS_DIR = "models/"
_PYDANTIC_ROOTS = frozenset({"BaseModel", "RootModel"})
#: A field annotated with one of these is not a model field.
_NON_FIELD_ANNOTATIONS = ("ClassVar", "PrivateAttr")


@dataclass(frozen=True)
class ClassInfo:
    """A class definition and the file it lives in."""

    path: Path
    node: ast.ClassDef


@dataclass(frozen=True)
class ModelField:
    """A Pydantic field: its name, owning class and line."""

    name: str
    owner: str
    path: Path
    line: int


@dataclass(frozen=True)
class Column:
    """An ORM column: attribute name, database column name, owning table class and the call defining it."""

    attr: str
    name: str
    owner: str
    path: Path
    line: int
    call: ast.Call


@dataclass
class AppIndex:
    """Every app module parsed once, plus the class table and the response schemas."""

    root: Path
    trees: dict[Path, ast.Module] = field(default_factory=dict)
    classes: dict[str, list[ClassInfo]] = field(default_factory=dict)

    def app_rel(self, path: Path) -> str:
        """Return path relative to the app package root."""
        rel = app_relative(path)
        if rel is None:
            raise ValueError(f"{path} is outside the app tree")
        return rel

    def modules_where(self, prefix: str) -> list[Path]:
        """Return the indexed modules whose app-relative path starts with prefix."""
        return [p for p in self.trees if self.app_rel(p).startswith(prefix)]

    def class_named(self, name: str) -> ClassInfo | None:
        """Return the single class called name, or None when it is absent or ambiguous."""
        found = self.classes.get(name, [])
        return found[0] if len(found) == 1 else None

    def mro_names(self, name: str, *, _seen: frozenset[str] = frozenset()) -> list[str]:
        """Return name and every base class name reachable through classes in the app, nearest first."""
        info = self.class_named(name)
        if info is None or name in _seen:
            return [name]
        names = [name]
        for base in info.node.bases:
            base_name = _base_name(base)
            if base_name is not None:
                names.extend(self.mro_names(base_name, _seen=_seen | {name}))
        return names

    def is_pydantic(self, name: str) -> bool:
        """Whether the class derives from a Pydantic root through classes in the app."""
        return any(n in _PYDANTIC_ROOTS for n in self.mro_names(name))

    def model_fields(self, name: str) -> list[ModelField]:
        """Return the fields a Pydantic model declares, its bases' included."""
        fields: dict[str, ModelField] = {}
        for owner in reversed(self.mro_names(name)):
            info = self.class_named(owner)
            if info is None:
                continue
            for statement in info.node.body:
                if (
                    isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                    and not any(
                        marker in ast.unparse(statement.annotation) or _is_private_attr(statement)
                        for marker in _NON_FIELD_ANNOTATIONS
                    )
                    and not statement.target.id.startswith("_")
                ):
                    fields[statement.target.id] = ModelField(
                        statement.target.id, owner, info.path, statement.lineno
                    )
        return list(fields.values())


def _is_private_attr(statement: ast.AnnAssign) -> bool:
    return isinstance(statement.value, ast.Call) and ast.unparse(statement.value.func).endswith(
        "PrivateAttr"
    )


def _base_name(base: ast.expr) -> str | None:
    node = base.value if isinstance(base, ast.Subscript) else base
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def app_root_of(path: Path) -> Path | None:
    """Return the app package directory containing path, or None outside one."""
    rel = app_relative(path.resolve())
    if rel is None:
        return None
    resolved = path.resolve().as_posix()
    return Path(resolved.removesuffix(rel))


@cache
def load(root: Path) -> AppIndex:
    """Parse every non-test, non-migration module under the app root once."""
    index = AppIndex(root=root)
    for path in sorted(root.rglob("*.py")):
        posix = path.as_posix()
        if any(segment in posix for segment in _SKIP_SEGMENTS):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        index.trees[path] = tree
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                index.classes.setdefault(node.name, []).append(ClassInfo(path, node))
    return index


def table_columns(index: AppIndex) -> list[Column]:
    """Return every ORM column declared on a table class under app/db/tables."""
    columns: list[Column] = []
    for path in index.modules_where(_TABLES_DIR):
        for node in index.trees[path].body:
            if not (isinstance(node, ast.ClassDef) and _has_tablename(node)):
                continue
            for statement in node.body:
                if not (
                    isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                    and isinstance(statement.value, ast.Call)
                    and "relationship" not in ast.unparse(statement.value.func)
                ):
                    continue
                call = statement.value
                named = call.args[0] if call.args else None
                db_name = (
                    named.value
                    if isinstance(named, ast.Constant) and isinstance(named.value, str)
                    else statement.target.id
                )
                columns.append(
                    Column(statement.target.id, db_name, node.name, path, statement.lineno, call)
                )
    return columns


def _has_tablename(node: ast.ClassDef) -> bool:
    return any(
        isinstance(s, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in s.targets)
        for s in node.body
    )


def string_constants(tree: ast.AST) -> set[str]:
    """Return every string literal in the tree."""
    return {
        n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }


def _refs(node: object, out: set[str]) -> None:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            out.add(ref.rsplit("/", 1)[-1])
        for value in node.values():
            _refs(value, out)
    elif isinstance(node, list):
        for value in node:
            _refs(value, out)


@cache
def response_properties(openapi: Path) -> dict[str, frozenset[str]]:
    """Return each response-reachable schema's property names; empty when the spec is absent."""
    if not openapi.is_file():
        return {}
    spec = json.loads(openapi.read_text(encoding="utf-8"))
    schemas: dict[str, dict[str, object]] = spec.get("components", {}).get("schemas", {})
    pending: set[str] = set()
    for operations in spec.get("paths", {}).values():
        for operation in operations.values():
            if isinstance(operation, dict):
                _refs(operation.get("responses", {}), pending)
    reachable: dict[str, frozenset[str]] = {}
    while pending:
        name = pending.pop()
        if name in reachable or name not in schemas:
            continue
        properties = schemas[name].get("properties", {})
        reachable[name] = frozenset(properties) if isinstance(properties, dict) else frozenset()
        nested: set[str] = set()
        _refs(schemas[name], nested)
        pending |= nested - reachable.keys()
    return reachable
