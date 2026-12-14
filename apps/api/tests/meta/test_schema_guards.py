"""One walk of every table per defect class, so a current or future instance fails mechanically.

A column a rule does not fit declares why in its own definition (app/db/tables/column_kinds.py);
there is no exception list.
"""

from __future__ import annotations

import re

from sqlalchemy import CheckConstraint, Column, DateTime, Text, Time

from app.db.tables import metadata
from app.db.tables.column_kinds import DECLARED, ColumnKind, DeclaredKind
from app.db.tables.columns import AwareDateTime
from tests.meta.schema_models import (
    Field,
    columns,
    is_closed,
    is_optional,
    repository_classes,
    repository_fields,
    row_fields,
)

_CHECKED_COLUMN = re.compile(r'"?(\w+)"?\s+(?:IN\b|<@|~)')
_CLOSED_NAME = re.compile(
    r"(^|_)(status|type|kind|mode|state|role|platform|channel|provider|house|priority|outcome"
    r"|scope|target|frequency|interval|classifier|scheme|category|currency|trigger_name"
    r"|channel_priority|reason)$"
)
_REFERENCE_NAME = re.compile(r"(_id|^created_by)$")


def _is_text(column: Column[object]) -> bool:
    return isinstance(column.type, Text) or isinstance(
        getattr(column.type, "item_type", None), Text
    )


def _checked_columns() -> set[str]:
    checked: set[str] = set()
    for table in metadata.sorted_tables:
        for constraint in table.constraints:
            if isinstance(constraint, CheckConstraint):
                checked.update(
                    f"{table.name}.{match.group(1)}"
                    for match in _CHECKED_COLUMN.finditer(str(constraint.sqltext))
                )
    return checked


#: The kinds that say a closed-set-looking text column stays open.
_OPEN_KINDS = frozenset({ColumnKind.PROVIDER_VOCABULARY, ColumnKind.FREE_LABEL})
#: The kinds that say an id column references no row of ours.
_UNREFERENCED_KINDS = frozenset(
    {ColumnKind.EXTERNAL_ID, ColumnKind.OWN_HANDLE, ColumnKind.PROCESS_ID}
)


def _declared(column: Column[object]) -> ColumnKind | None:
    declared: DeclaredKind | None = column.info.get(DECLARED)
    return None if declared is None else declared.kind


def test_a_field_typed_as_a_closed_set_has_a_check_on_its_column() -> None:
    checked = _checked_columns()
    unchecked = {
        f"{table}.{name}"
        for source in (repository_fields(), row_fields())
        for table, fields in source.items()
        for name, field in fields.items()
        if is_closed(field.annotation) and f"{table}.{name}" not in checked
    }
    assert sorted(unchecked) == []


def test_a_text_column_named_for_a_closed_set_has_a_check_or_declares_it_open() -> None:
    checked = _checked_columns()
    unchecked = {
        f"{table.name}.{column.name}"
        for table, column in columns()
        if _is_text(column)
        and _CLOSED_NAME.search(column.name)
        and f"{table.name}.{column.name}" not in checked
        and _declared(column) not in _OPEN_KINDS
    }
    assert sorted(unchecked) == []


def test_an_id_column_is_a_foreign_key_or_declares_what_it_names() -> None:
    loose = {
        f"{table.name}.{column.name}"
        for table, column in columns()
        if _REFERENCE_NAME.search(column.name)
        and not column.foreign_keys
        and not column.primary_key
        and _declared(column) not in _UNREFERENCED_KINDS
    }
    assert sorted(loose) == []


def test_a_declared_column_is_neither_a_foreign_key_nor_checked() -> None:
    """A kind explains a missing constraint, so one on a constrained column is stale."""
    checked = _checked_columns()
    stale = {
        f"{table.name}.{column.name}"
        for table, column in columns()
        if _declared(column) is not None
        and (column.foreign_keys or f"{table.name}.{column.name}" in checked)
    }
    assert sorted(stale) == []


def _null_disagreements() -> set[str]:
    disagreements: set[str] = set()
    sources: list[dict[str, dict[str, Field]]] = [repository_fields(), row_fields()]
    for source in sources:
        for table_name, fields in source.items():
            table = metadata.tables[table_name]
            for name, field in fields.items():
                column = table.columns[name]
                if column.computed is not None:
                    continue
                if column.nullable:
                    agrees = is_optional(field.annotation)
                else:
                    # A NOT NULL column's model may omit it only where the database fills it.
                    agrees = not is_optional(field.annotation) or column.server_default is not None
                if not agrees:
                    disagreements.add(f"{table_name}.{name}")
    return disagreements


def test_a_model_field_and_its_column_agree_on_null() -> None:
    assert sorted(_null_disagreements()) == []


def test_every_created_at_is_the_shared_column() -> None:
    drifted = sorted(
        table.name
        for table in metadata.sorted_tables
        if (column := table.columns.get("created_at")) is not None
        and not (
            not column.nullable
            and isinstance(column.type, AwareDateTime)
            and column.server_default is not None
            and str(getattr(column.server_default, "arg", "")) == "now()"
        )
    )
    assert drifted == []


def test_a_column_a_repository_stores_blank_as_null_refuses_blank() -> None:
    blank_refused = {
        f"{table.name}.{match.group(1)}"
        for table in metadata.sorted_tables
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
        for match in re.finditer(r"\"?(\w+)\"? <> ''", str(constraint.sqltext))
    }
    declared = {
        f"{repository._table.name}.{name}"
        for repository in repository_classes()
        for name in repository.blank_is_null
    }
    assert sorted(declared - blank_refused) == []


def test_every_timestamp_column_refuses_a_naive_datetime() -> None:
    naive_capable = sorted(
        f"{table.name}.{column.name}"
        for table in metadata.sorted_tables
        for column in table.columns
        if isinstance(column.type, (DateTime, Time))
    )
    assert naive_capable == []
