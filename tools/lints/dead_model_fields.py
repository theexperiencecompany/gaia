"""Every Pydantic model field under app/models is read outside its own module.

A field nothing reads is carried, validated, stored and shipped for nobody. A field of a response
schema, or of one a subclass serves, is read by the client, so it counts. A model that spells a shape another system owns derives
WireModel: its fields are sent to or parsed from that system whole, so no app code reads each one.
A dumped model splatted into a model class (C(**x.model_dump())) reads the class's field names.
A model's own methods reading a field through self count: the field drives behaviour the model owns.
A field spelling a recorded_fact column is written for analysis and read by SQL, and one spelling
a column some response carries is how that column is written.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _common import Violation, parse_module
from _schema_index import (
    SchemaIndex,
    app_root_of,
    load,
    response_properties,
    string_constants,
    table_columns,
)
from dead_columns import is_recorded_fact

RULE = "dead-model-fields"
WHY = "a model field nothing reads is carried, validated and stored for nobody"
DOC = "tools/lints/README.md#dead-model-fields"

_MODELS_DIR = "models/"
_TABLES_DIR = "db/tables/"
_WIRE_BASE = "WireModel"
_OUTSIDE_APP_SOURCES = ("scripts",)
#: How FastAPI suffixes a schema that has distinct input and output shapes.
_SCHEMA_SUFFIXES = ("-Input", "-Output")


def _self_reads(tree: ast.AST) -> set[str]:
    """Return the attributes a model's own methods read through self."""
    return {
        n.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute)
        and isinstance(n.ctx, ast.Load)
        and isinstance(n.value, ast.Name)
        and n.value.id == "self"
    }


def _is_dump_splat(keyword: ast.keyword) -> bool:
    value = keyword.value
    return (
        keyword.arg is None
        and isinstance(value, ast.Call)
        and isinstance(value.func, ast.Attribute)
        and value.func.attr == "model_dump"
    )


def _splatted_into(tree: ast.AST, index: SchemaIndex) -> set[str]:
    """Return the field names of every model class a dumped model is splatted into.

    Whatever is dumped is read field by field to build that class, so its fields of the same
    names are read.
    """
    return {
        field.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and index.is_pydantic(node.func.id)
        and any(_is_dump_splat(keyword) for keyword in node.keywords)
        for field in index.model_fields(node.func.id)
    }


def _names_read_by(tree: ast.AST) -> set[str]:
    names = string_constants(tree)
    names |= {a for n in ast.walk(tree) if isinstance(n, ast.MatchClass) for a in n.kwd_attrs}
    names |= {
        n.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load)
    }
    return names


def _readers(index: SchemaIndex) -> dict[str, set[Path]]:
    """Return, for each name, the modules that read it by attribute or by string."""
    readers: dict[str, set[Path]] = {}
    trees = dict(index.trees)
    for source in _OUTSIDE_APP_SOURCES:
        for path in sorted((index.root.parent / source).rglob("*.py")):
            trees[path] = parse_module(path)
    for path, tree in trees.items():
        if path in index.trees and index.app_rel(path).startswith(_TABLES_DIR):
            continue
        for name in _names_read_by(tree) | _splatted_into(tree, index):
            readers.setdefault(name, set()).add(path)
    return readers


def _served(root: Path) -> dict[str, frozenset[str]]:
    """Return each response schema's properties under the model class name that produced it."""
    served: dict[str, frozenset[str]] = {}
    for schema, properties in response_properties(root.parent / "openapi.json").items():
        name = next(
            (schema.removesuffix(s) for s in _SCHEMA_SUFFIXES if schema.endswith(s)), schema
        )
        served[name] = served.get(name, frozenset()) | properties
    return served


def check(files: list[Path]) -> list[Violation]:
    """Flag fields of the scanned model modules that no other module reads and no response carries."""
    roots = {root for f in files if (root := app_root_of(f)) is not None}
    scanned = {f.resolve() for f in files}
    violations: list[Violation] = []
    for root in roots:
        index = load(root)
        models = [
            name
            for name, infos in index.classes.items()
            if index.is_pydantic(name)
            and _WIRE_BASE not in index.mro_names(name)
            and any(index.app_rel(i.path).startswith(_MODELS_DIR) for i in infos)
        ]
        candidates = [
            (model, f)
            for model in models
            for f in index.model_fields(model)
            if f.owner == model and f.path.resolve() in scanned
        ]
        if not candidates:
            continue
        readers = _readers(index)
        served = _served(root)
        carried = frozenset().union(*served.values())
        stored = {c.name for c in table_columns(index) if is_recorded_fact(c) or c.name in carried}
        for model, field in candidates:
            if readers.get(field.name, set()) - {field.path}:
                continue
            if field.name in _self_reads(index.trees[field.path]):
                continue
            descendants = (name for name in served if model in index.mro_names(name))
            if (
                any(field.name in served.get(name, frozenset()) for name in (model, *descendants))
                or field.name in stored
            ):
                continue
            violations.append(
                Violation(
                    path=field.path,
                    line=field.line,
                    detail=f"{model}.{field.name} is never read outside {field.path.name}",
                    fix="delete the field and every place that sets it; derive WireModel only for a shape another system owns",
                )
            )
    return violations
