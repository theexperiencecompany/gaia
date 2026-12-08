"""Every CHECK the migrations built admits exactly the values its Python enum or Literal has now.

alembic check compares columns, types, indexes and foreign keys but not CHECK constraints, so a
member added to a StrEnum without a revision would only show up as a refused write in production.
The table models build each CHECK from the enum (app/db/tables/columns.py), so comparing the
quoted values of every model CHECK with the same-named constraint in a migrated database is
comparing the enum with the schema.
"""

from __future__ import annotations

from collections.abc import Iterator
from enum import Enum
import importlib
import pkgutil
import re
import types
from typing import Literal, Union, get_args, get_origin, get_type_hints

import pytest
from sqlalchemy import CheckConstraint, Enum as SqlEnum, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import repositories
from app.db.postgresql import Base
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables import metadata
from app.db.tables.columns import EnumText

_QUOTED = re.compile(r"'((?:[^']|'')*)'")
_CHECKED_COLUMN = re.compile(r'"?(\w+)"?\s+(?:IN\b|<@)')
_COLLECTIONS = (list, tuple, set, frozenset)


def _quoted_values(sql: str) -> set[str]:
    return {value.replace("''", "'") for value in _QUOTED.findall(sql)}


def _model_checks() -> dict[tuple[str, str], str]:
    checks: dict[tuple[str, str], str] = {}
    for table in metadata.sorted_tables:
        for constraint in table.constraints:
            if isinstance(constraint, CheckConstraint) and _QUOTED.search(str(constraint.sqltext)):
                name = str(constraint.name)
                if not name.startswith(table.name):
                    name = f"{table.name}_{name}_check"
                checks[(table.name, name)] = str(constraint.sqltext)
    return checks


async def test_every_model_check_matches_the_migrated_schema(pg_engine: AsyncEngine) -> None:
    async with pg_engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT rel.relname, con.conname, pg_get_constraintdef(con.oid) "
                "FROM pg_constraint con JOIN pg_class rel ON rel.oid = con.conrelid "
                "WHERE con.contype = 'c'"
            )
        )
        database = {(str(r[0]), str(r[1])): str(r[2]) for r in rows}

    model = _model_checks()
    assert model, "no CHECK constraint with values found on the table models"
    missing = sorted(key for key in model if key not in database)
    drifted = {
        key: (sorted(_quoted_values(sql)), sorted(_quoted_values(database[key])))
        for key, sql in model.items()
        if key in database and _quoted_values(sql) != _quoted_values(database[key])
    }
    assert missing == []
    assert drifted == {}


@pytest.mark.parametrize(
    ("model_sql", "database_sql", "equal"),
    [
        (
            "status IN ('active', 'pending')",
            "CHECK ((status = ANY (ARRAY['pending'::text, 'active'::text])))",
            True,
        ),
        (
            "status IN ('active', 'pending', 'paused')",
            "CHECK ((status = ANY (ARRAY['pending'::text, 'active'::text])))",
            False,
        ),
        ("note IN ('it''s')", "CHECK ((note = 'it''s'::text))", True),
    ],
)
def test_values_compare_regardless_of_how_postgres_spells_the_check(
    model_sql: str, database_sql: str, *, equal: bool
) -> None:
    assert (_quoted_values(model_sql) == _quoted_values(database_sql)) is equal


def _is_closed(annotation: object) -> bool:
    """Whether a field holds a closed value set: an Enum or Literal, alone, optional or in a list."""
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType) or origin in _COLLECTIONS:
        return any(_is_closed(arg) for arg in get_args(annotation) if arg is not type(None))
    return origin is Literal or (isinstance(annotation, type) and issubclass(annotation, Enum))


def _repositories() -> Iterator[type[PostgresRepository]]:
    for module in pkgutil.iter_modules(repositories.__path__):
        importlib.import_module(f"{repositories.__name__}.{module.name}")
    pending: list[type[PostgresRepository]] = list(PostgresRepository.__subclasses__())
    while pending:
        repository = pending.pop()
        pending.extend(repository.__subclasses__())
        if "_table" in vars(repository):
            yield repository


def test_every_closed_field_has_a_check_on_its_column() -> None:
    unchecked: set[str] = set()
    for repository in _repositories():
        table = repository._table
        checked = {
            match.group(1)
            for constraint in table.constraints
            if isinstance(constraint, CheckConstraint)
            for match in _CHECKED_COLUMN.finditer(str(constraint.sqltext))
        }
        for name, field in repository.document_model.model_fields.items():
            if name in repository._columns and _is_closed(field.annotation) and name not in checked:
                unchecked.add(f"{table.name}.{name}")
    assert sorted(unchecked) == []


def test_no_column_uses_a_native_enum_type() -> None:
    native = sorted(
        f"{table.name}.{column.name}"
        for table in metadata.sorted_tables
        for column in table.columns
        if isinstance(column.type, SqlEnum)
    )
    assert native == []


def _enum_of(annotation: object) -> type[Enum] | None:
    members = [arg for arg in get_args(annotation) if arg is not type(None)] or [annotation]
    enums = [arg for arg in members if isinstance(arg, type) and issubclass(arg, Enum)]
    return enums[0] if len(enums) == 1 and len(members) == 1 else None


def test_every_enum_annotated_column_loads_as_its_enum() -> None:
    plain = sorted(
        f"{mapper.local_table}.{column.key}"
        for mapper in Base.registry.mappers
        for column in mapper.columns
        if (hint := get_type_hints(mapper.class_).get(column.key)) is not None
        and _enum_of(get_args(hint)[0]) is not None
        and not isinstance(column.type, EnumText)
    )
    assert plain == []
