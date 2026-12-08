"""Every Pydantic model field under app/models is read outside its own module.

A field nothing reads is carried, validated, stored and shipped for nobody. A field of a response
schema is read by the client, so it counts. A model that spells a shape another system owns derives
WireModel: its fields are sent to or parsed from that system whole, so no app code reads each one.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _app_index import AppIndex, app_root_of, load, response_properties, string_constants
from _common import Violation

RULE = "dead-model-fields"
WHY = "a model field nothing reads is carried, validated and stored for nobody"
DOC = "tools/lints/README.md#dead-model-fields"

_MODELS_DIR = "models/"
_TABLES_DIR = "db/tables/"
_WIRE_BASE = "WireModel"
_OUTSIDE_APP_SOURCES = ("scripts",)
#: How FastAPI suffixes a schema that has distinct input and output shapes.
_SCHEMA_SUFFIXES = ("-Input", "-Output")


def _names_read_by(tree: ast.AST) -> set[str]:
    names = string_constants(tree)
    names |= {
        n.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load)
    }
    return names


def _readers(index: AppIndex) -> dict[str, set[Path]]:
    """Return, for each name, the modules that read it by attribute or by string."""
    readers: dict[str, set[Path]] = {}
    trees = dict(index.trees)
    for source in _OUTSIDE_APP_SOURCES:
        for path in sorted((index.root.parent / source).rglob("*.py")):
            trees[path] = ast.parse(path.read_text(encoding="utf-8"))
    for path, tree in trees.items():
        if path in index.trees and index.app_rel(path).startswith(_TABLES_DIR):
            continue
        for name in _names_read_by(tree):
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
        for model, field in candidates:
            if readers.get(field.name, set()) - {field.path}:
                continue
            if field.name in served.get(model, frozenset()):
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
