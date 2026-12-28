"""The schema rules every table follows, derived once from the models instead of declared per table.

Three rules sit here so no table has to remember them and a table added later gets them for free:
a table's comment is its class docstring, a text key refuses the empty string, and a foreign key
has an index to look its children up by. scripts/schema_db.py checks each against a migrated
database; the migrations spell the same objects out, and mise db:check keeps the two equal.
"""

import inspect
import re
from typing import TypeVar

from sqlalchemy import Index, MetaData, Table, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeEngine

from app.db.tables.columns import not_blank
from app.db.timeline_rules import NotRecorded, Records, RecordsWork, register_rule

_T = TypeVar("_T")

_STRING_LITERAL = re.compile(r"'(?:[^']|'')*'")
_NOT_NULL_TERM = re.compile(r"\b(\w+) IS NOT NULL")


def _is_text(column_type: TypeEngine[_T]) -> bool:
    return column_type.compile(dialect=postgresql.dialect()) == "TEXT"


def _constrained_names(table: Table) -> set[str]:
    """Return the columns some CHECK of table mentions, ignoring what sits inside quotes."""
    mentioned: set[str] = set()
    for constraint in table.constraints:
        sqltext = getattr(constraint, "sqltext", None)
        if sqltext is None:
            continue
        # pragma: no mutate start — any placeholder text drops the quoted words just the same
        words = set(re.findall(r"\w+", _STRING_LITERAL.sub("", str(sqltext))))
        # pragma: no mutate end
        mentioned |= {column.name for column in table.columns if column.name in words}
    return mentioned


def _key_columns(table: Table) -> set[str]:
    """Return the columns of table's primary key and unique constraints."""
    keyed = {column.name for column in table.primary_key.columns}
    for constraint in table.constraints:
        if isinstance(constraint, UniqueConstraint):
            keyed |= {column.name for column in constraint.columns}
    return keyed


def _add_key_checks(table: Table) -> None:
    """Give each text key column neither a foreign key nor a CHECK a not-blank CHECK."""
    referencing = {column.name for fk in table.foreign_key_constraints for column in fk.columns}
    skip = referencing | _constrained_names(table)
    for column in table.columns:
        if column.name in _key_columns(table) - skip and _is_text(column.type):
            table.append_constraint(not_blank(column.name))


_DIALECT = "postgresql"
_PARTIAL_PREDICATE = "where"


def _usable_for(index: Index, key: list[str]) -> bool:
    """Whether index serves a lookup on key: no predicate, or only "key column IS NOT NULL" terms."""
    where = index.dialect_options[_DIALECT][_PARTIAL_PREDICATE]
    if where is None:
        return True
    predicate = str(where)
    tested = _NOT_NULL_TERM.findall(predicate)
    leftover = re.sub(r"\bAND\b|[()\s]", "", _NOT_NULL_TERM.sub("", predicate))
    return not leftover and set(tested) <= set(key)


def _covers(table: Table, key: list[str]) -> bool:
    """Whether a primary key, unique constraint or index leads with columns that include key."""
    leading = [list(table.primary_key.columns.keys())]
    leading += [
        list(constraint.columns.keys())
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    leading += [
        [column.name for column in index.columns]
        for index in table.indexes
        if _usable_for(index, key)
    ]
    return any(columns and set(key) <= set(columns) and columns[0] in key for columns in leading)


def _add_foreign_key_indexes(table: Table) -> None:
    """Index each foreign key's columns, so deleting a parent finds its children without a scan."""
    for fk in table.foreign_key_constraints:
        key = [column.name for column in fk.columns]
        if not _covers(table, key):
            Index(f"ix_{table.name}_{'_'.join(key)}", *fk.columns)


def _check_timeline(table: Table, row: type[DeclarativeBase]) -> None:
    """Raise when row never says what its table tells the timeline."""
    rule = getattr(row, "timeline", None)
    if not isinstance(rule, Records | RecordsWork | NotRecorded):
        raise TypeError(
            f"{row.__name__} declares no timeline: say what a change to {table.name} means to the"
            " user with Records or RecordsWork, or why it is no news with NotRecorded"
            " (app/db/timeline_rules.py)"
        )
    register_rule(table, rule)


def apply_schema_rules(base: type[DeclarativeBase], metadata: MetaData) -> None:
    """Apply the schema rules to every table of base once all its table modules are imported."""
    for mapper in base.registry.mappers:
        described = mapper.local_table
        if not isinstance(described, Table):
            raise TypeError(f"{mapper.class_.__name__} maps something other than a table")
        described.comment = inspect.getdoc(mapper.class_)
        _check_timeline(described, mapper.class_)
    for table in metadata.sorted_tables:
        _add_key_checks(table)
        _add_foreign_key_indexes(table)
