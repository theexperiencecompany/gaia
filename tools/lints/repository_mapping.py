"""A repository's document model and its table describe the same row: every field has a column and every column a field.

The base repository reads and writes a document by matching field names to column names, so a field
with no column is dropped on write and a column with no field is never read back. A field the
repository builds from several columns or child rows is declared in composed_fields; the columns it
composes are named in the repository's own module. A column the database computes for itself
(a Computed column) is not part of the document.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _column_usage import Usage, usage_of
from _common import Violation, walk
from _schema_index import Column, SchemaIndex, app_root_of, load, table_columns
from dead_columns import is_leaving

RULE = "repository-mapping"
WHY = (
    "a document field with no column is dropped on write; a column with no field is never read back"
)
DOC = "tools/lints/README.md#repository-mapping"

_REPOSITORIES_DIR = "db/repositories/"
_TABLES_DIR = "db/tables/"
_MAPPED = ("table", "document_model", "composed_fields")


def _module_strings(tree: ast.Module) -> dict[str, str]:
    """Return the module-level NAME = "text" constants."""
    return {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def _class_assignments(node: ast.ClassDef) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for statement in node.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name) and target.id in _MAPPED:
                    found[target.id] = statement.value
        elif (
            isinstance(statement, ast.AnnAssign)
            and statement.value is not None
            and isinstance(statement.target, ast.Name)
            and statement.target.id in _MAPPED
        ):
            found[statement.target.id] = statement.value
    return found


def _composed(value: ast.expr, strings: dict[str, str]) -> set[str]:
    """Return the field names a composed_fields value lists: strings or module constants holding them."""
    names: set[str] = set()
    for node in walk(value):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.add(node.value)
        elif isinstance(node, ast.Name) and node.id in strings:
            names.add(strings[node.id])
    return names


def _name_of(value: ast.expr) -> str | None:
    return value.id if isinstance(value, ast.Name) else None


def _mapping_of(index: SchemaIndex, name: str) -> dict[str, tuple[ast.expr, Path]]:
    """Return a repository class's mapping attributes, inherited ones included, nearest definition winning."""
    merged: dict[str, tuple[ast.expr, Path]] = {}
    for owner in reversed(index.mro_names(name)):
        info = index.class_named(owner)
        if info is not None:
            for key, value in _class_assignments(info.node).items():
                merged[key] = (value, info.path)
    return merged


def _database_owned(column: Column) -> bool:
    """Return whether the database fills the column in alone: Computed, or updated_at which the touch trigger keeps."""
    return any(
        isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", None))
        in ("Computed", "updated_at_column")
        for node in walk(column.call)
    )


def _names_the_repositories_use(index: SchemaIndex) -> set[str]:
    """Return every name the repository modules and the tables' shared constants mention."""
    names: set[str] = set()
    for path, tree in index.trees.items():
        rel = index.app_rel(path)
        if rel.startswith(_TABLES_DIR):
            tree = ast.Module(
                body=[n for n in tree.body if not isinstance(n, ast.ClassDef)], type_ignores=[]
            )
        elif not rel.startswith(_REPOSITORIES_DIR):
            continue
        for node in walk(tree):
            if isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, ast.keyword) and node.arg:
                names.add(node.arg)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                names.add(node.value)
    return names


class _Mapping:
    """One repository's table, document model and composed fields, resolved from the source."""

    def __init__(self, repository: str, table: str, model: str, composed: set[str]) -> None:
        self.repository = repository
        self.table = table
        self.model = model
        self.composed = composed


def _resolve(index: SchemaIndex, repository: str) -> _Mapping | None:
    mapping = _mapping_of(index, repository)
    if "table" not in mapping or "document_model" not in mapping:
        return None
    table = _name_of(mapping["table"][0])
    model = _name_of(mapping["document_model"][0])
    if table is None or model is None or index.class_named(model) is None:
        return None
    composed: set[str] = set()
    if "composed_fields" in mapping:
        value, path = mapping["composed_fields"]
        composed = _composed(value, _module_strings(index.trees[path]))
    return _Mapping(repository, table, model, composed)


def _violations_of(
    index: SchemaIndex,
    mapping: _Mapping,
    columns: list[Column],
    usage: Usage,
    owned: set[str],
    scanned: set[Path],
) -> list[Violation]:
    own_columns = [c for c in columns if c.owner == mapping.table]
    column_names = {c.name for c in own_columns}
    fields = index.model_fields(mapping.model)
    field_names = {f.name for f in fields}
    violations = [
        Violation(
            path=f.path,
            line=f.line,
            detail=f"{mapping.model}.{f.name} has no column in {mapping.table}",
            fix="add the column in 0002_schema.py, declare the field in composed_fields, or drop the field",
        )
        for f in fields
        if f.name not in column_names | mapping.composed and f.path.resolve() in scanned
    ]
    violations += [
        Violation(
            path=c.path,
            line=c.line,
            detail=f"{mapping.table}.{c.name} has no field on {mapping.model}",
            fix="add the field to the document, or delete the column",
        )
        for c in own_columns
        if not (_database_owned(c) or is_leaving(c))
        and c.path.resolve() in scanned
        and not (c.name in field_names | mapping.composed or c.name in owned or usage.in_family(c))
    ]
    return violations


def check(files: list[Path]) -> list[Violation]:
    """Flag a mapped document field with no column, and a stored column with no field."""
    roots = {root for f in files if (root := app_root_of(f)) is not None}
    scanned = {f.resolve() for f in files}
    violations: list[Violation] = []
    for root in roots:
        index = load(root)
        columns = table_columns(index)
        usage = usage_of(index)
        owned = _names_the_repositories_use(index)
        for repository, infos in sorted(index.classes.items()):
            if not any(index.app_rel(i.path).startswith(_REPOSITORIES_DIR) for i in infos):
                continue
            mapping = _resolve(index, repository)
            if mapping is not None:
                violations += _violations_of(index, mapping, columns, usage, owned, scanned)
    return list(dict.fromkeys(violations))
