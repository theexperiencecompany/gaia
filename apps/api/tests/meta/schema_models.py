"""Which model field each table column stores: the one map the schema guards walk."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
import importlib
from pathlib import Path
import pkgutil
import types
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints

from sqlalchemy import Column, Table

from app.db import repositories
from app.db.postgresql import Base
from app.db.repositories.postgres_base import _PostgresBase
from app.db.tables import metadata

_COLLECTIONS = (list, tuple, set, frozenset)
_UNION = (Union, types.UnionType)
VERDICTS = Path(__file__).parent


@dataclass(frozen=True)
class Field:
    """A model's claim about one column: its annotation, and whether the model must supply it."""

    annotation: object
    required: bool


def is_optional(annotation: object) -> bool:
    return get_origin(annotation) in _UNION and type(None) in get_args(annotation)


def is_closed(annotation: object) -> bool:
    """Whether an annotation is a closed value set: an Enum or Literal, alone, optional or in a list."""
    origin = get_origin(annotation)
    if origin in _UNION or origin in _COLLECTIONS:
        return any(is_closed(arg) for arg in get_args(annotation) if arg is not type(None))
    return origin is Literal or (isinstance(annotation, type) and issubclass(annotation, Enum))


def repository_classes() -> Iterator[type[_PostgresBase[Any, Any]]]:
    """Yield one repository class per table it maps, abstract bases and table-sharing subclasses left out."""
    for module in pkgutil.iter_modules(repositories.__path__):
        importlib.import_module(f"{repositories.__name__}.{module.name}")
    seen: set[str] = set()
    pending = list(_PostgresBase.__subclasses__())
    while pending:
        repository = pending.pop()
        pending.extend(repository.__subclasses__())
        if "_table" in vars(repository) and repository._table.name not in seen:
            seen.add(repository._table.name)
            yield repository


def repository_fields() -> dict[str, dict[str, Field]]:
    """Return, per table, the document fields of its repository that name a column."""
    return {
        repository._table.name: {
            name: Field(field.annotation, field.is_required())
            for name, field in repository.document_model.model_fields.items()
            if name in repository._columns
        }
        for repository in repository_classes()
    }


def row_fields() -> dict[str, dict[str, Field]]:
    """Return, per table, what each mapped row attribute is annotated as."""
    fields: dict[str, dict[str, Field]] = {}
    for mapper in Base.registry.mappers:
        hints = get_type_hints(mapper.class_)
        fields[mapper.class_.__tablename__] = {
            column.name: Field(get_args(hints[column.key])[0], required=True)
            for column in mapper.columns
            if column.key in hints
        }
    return fields


def columns() -> Iterator[tuple[Table, Column[object]]]:
    for table in metadata.sorted_tables:
        for column in table.columns:
            yield table, column


def read_verdicts(name: str) -> dict[str, str]:
    """Parse a verdict file: one "table.column: reason" per line; comments and blanks are ignored."""
    verdicts: dict[str, str] = {}
    for line in (VERDICTS / name).read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            key, _, reason = line.partition(":")
            if not reason.strip():
                raise ValueError(f"{name}: {key!r} has no reason")
            verdicts[key.strip()] = reason.strip()
    return verdicts
