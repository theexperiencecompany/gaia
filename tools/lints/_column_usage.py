"""The names app code and its operational scripts read and write, collected once for the column rules."""

from __future__ import annotations

import ast
import functools
import re

from _common import nodes_of, parse_module, walk
from _schema_index import Column, SchemaIndex, string_constants

_TABLES_DIR = "db/tables/"
#: Code outside app/ that reads and writes the same tables: operational scripts and the migration tooling.
_OUTSIDE_APP_SOURCES = ("scripts", "../../tools/db-migration/src")
_PREFIX = re.compile(r"[a-z]+(?:_[a-z]+)*_")
_INSERT_COLUMNS = re.compile(r"INSERT\s+INTO\s+(?:\w+\.)?\w+\s*\(([^)]*)\)", re.IGNORECASE)


class Usage:
    """The names app code reads and writes, collected once."""

    def __init__(self, index: SchemaIndex) -> None:
        self.index = index
        self.reads: set[str] = set()
        self.writes: set[str] = set()
        #: (prefix, model): columns spelled prefix + one of the model's fields.
        self.families: set[tuple[str, str]] = set()
        for path, tree in index.trees.items():
            if index.app_rel(path).startswith(_TABLES_DIR):
                tree = ast.Module(
                    body=[n for n in tree.body if not isinstance(n, ast.ClassDef)], type_ignores=[]
                )
            self._collect(tree)
            self.writes |= _columns_a_trigger_inserts(tree)
            self.writes |= _fields_a_dump_hands_over(tree, index)
            self.families |= _families(tree, index)
        for source in _OUTSIDE_APP_SOURCES:
            for path in sorted((index.root.parent / source).rglob("*.py")):
                self._collect(parse_module(path), strings=False)

    def _collect(self, tree: ast.Module, *, strings: bool = True) -> None:
        for node in nodes_of(tree, ast.Attribute):
            (self.writes if isinstance(node.ctx, ast.Store) else self.reads).add(node.attr)
        self.writes |= {k.arg for k in nodes_of(tree, ast.keyword) if k.arg}
        if strings:
            constants = string_constants(tree)
            self.reads |= constants
            self.writes |= constants

    def in_family(self, column: Column) -> bool:
        """Whether a prefix family spells the column from a field of its model: snapshot_ + mime."""
        return any(
            column.name.startswith(prefix)
            and column.name.removeprefix(prefix) in {f.name for f in self.index.model_fields(model)}
            for prefix, model in self.families
        )

    def reaches(self, column: Column, names: set[str]) -> bool:
        """Whether the column's name, or a prefix family spelling it from a model field, is in names."""
        return column.attr in names or column.name in names or self.in_family(column)


@functools.cache
def usage_of(index: SchemaIndex) -> Usage:
    """Collect the app's names once per process; both column rules ask for them."""
    return Usage(index)


def _prefix_of(node: ast.expr, constants: dict[str, str]) -> str | None:
    value = node.value if isinstance(node, ast.Constant) else constants.get(getattr(node, "id", ""))
    return value if isinstance(value, str) and _PREFIX.fullmatch(value) else None


def _families(tree: ast.Module, index: SchemaIndex) -> set[tuple[str, str]]:
    """Return the (prefix, model) pairs a module spells columns with.

    Two shapes: a comprehension over Model.model_fields building f"prefix_{field}", and a call
    that hands a model class and a prefix constant to one helper (prefixed_values(Model, "mcp_", ...)).
    """
    constants = {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    families: set[tuple[str, str]] = set()
    for kind in (ast.DictComp, ast.ListComp, ast.SetComp, ast.GeneratorExp):
        for node in nodes_of(tree, kind):
            models = [
                g.iter.value.id
                for g in node.generators
                if isinstance(g.iter, ast.Attribute)
                and g.iter.attr == "model_fields"
                and isinstance(g.iter.value, ast.Name)
            ]
            if not models:
                continue
            heads = [
                n.values[0]
                for n in walk(node)
                if isinstance(n, ast.JoinedStr)
                and n.values
                and isinstance(n.values[0], ast.Constant)
            ]
            families |= {
                (prefix, model)
                for model in models
                for head in heads
                if (prefix := _prefix_of(head, constants)) is not None
            }
    for call in nodes_of(tree, ast.Call):
        prefixes = [p for arg in call.args if (p := _prefix_of(arg, constants)) is not None]
        if prefixes:
            families |= {
                (prefix, arg.id)
                for arg in call.args
                if isinstance(arg, ast.Name) and index.is_pydantic(arg.id)
                for prefix in prefixes
            }
    return families


def _fields_a_dump_hands_over(tree: ast.Module, index: SchemaIndex) -> set[str]:
    """Return the fields of a parameter's model splatted whole into a call: Note(**draft.model_dump())."""
    written: set[str] = set()
    for function in [*nodes_of(tree, ast.FunctionDef), *nodes_of(tree, ast.AsyncFunctionDef)]:
        models = {
            arg.arg: arg.annotation.id
            for arg in [*function.args.args, *function.args.kwonlyargs]
            if isinstance(arg.annotation, ast.Name) and index.is_pydantic(arg.annotation.id)
        }
        if not models:
            continue
        for node in walk(function):
            if (
                isinstance(node, ast.keyword)
                and node.arg is None
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and node.value.func.attr == "model_dump"
                and not {"include", "exclude"} & {k.arg for k in node.value.keywords}
                and isinstance(node.value.func.value, ast.Name)
                and (model := models.get(node.value.func.value.id)) is not None
            ):
                written |= {field.name for field in index.model_fields(model)}
    return written


def _columns_a_trigger_inserts(tree: ast.Module) -> set[str]:
    """Return the column names a module-level SQL string inserts, the trigger functions' writes."""
    return {
        column.strip()
        for constant in string_constants(tree)
        for match in _INSERT_COLUMNS.finditer(constant)
        for column in match.group(1).split(",")
    }
