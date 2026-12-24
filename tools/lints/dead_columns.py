"""Every ORM column is read and written somewhere in app/ outside the table and migration modules.

A column nothing reads is storage for nobody; a column nothing writes is always its default. Either
is a column to delete (table, migration, model field, repository), not to keep. The database writes
a generated, defaulted or identity column itself; a column a response schema carries is read by
the client; a repository's name-prefixed family (snapshot_<field>) is read and written through the
nested model whose field it spells. A column declared with recorded_fact(Reader) is written for
analysis and read by SQL, so it needs no app reader. A column declared with cli_owned(...) is read
and written by the self-host CLI over psql, so it needs neither. A generated column its table's
foreign key names is read by Postgres: it is there to be half of that key. One declared with
leaving() is dropped by the next release and must be used by nothing.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _column_usage import Usage
from _common import Violation
from _schema_index import Column, app_root_of, load, response_properties, table_columns

RULE = "dead-columns"
WHY = "a column nothing reads or nothing writes is dead storage that every migration, backup and model carries"
DOC = "tools/lints/README.md#dead-columns"

_DATABASE_WRITTEN = ("server_default", "default", "onupdate")
_DATABASE_WRITTEN_CALLS = ("Computed", "Identity", "created_at_column", "updated_at_column")


def is_recorded_fact(column: Column) -> bool:
    """Return whether the column declares itself a fact the app writes and only SQL reads."""
    return any(
        isinstance(node, ast.Call) and getattr(node.func, "id", None) == "recorded_fact"
        for node in ast.walk(column.call)
    )


def is_cli_owned(column: Column) -> bool:
    """Return whether the column declares the self-host CLI reads and writes it."""
    return any(
        isinstance(node, ast.Call) and getattr(node.func, "id", None) == "cli_owned"
        for node in ast.walk(column.call)
    )


def _is_half_of_a_key(column: Column, tree: ast.AST) -> bool:
    """Return whether the column is generated for a foreign key of its own table to hold."""
    if not any(
        isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Computed"
        for node in ast.walk(column.call)
    ):
        return False
    return any(
        isinstance(name, ast.Constant) and name.value == column.name
        for table in ast.walk(tree)
        if isinstance(table, ast.ClassDef) and table.name == column.owner
        for key in ast.walk(table)
        if isinstance(key, ast.Call)
        and getattr(key.func, "id", None) == "ForeignKeyConstraint"
        and key.args
        for name in ast.walk(key.args[0])
    )


def is_leaving(column: Column) -> bool:
    """Return whether the column declares the next release drops it."""
    return any(
        isinstance(node, ast.Call) and getattr(node.func, "id", None) == "leaving"
        for node in ast.walk(column.call)
    )


def _written_by_database(column: Column) -> bool:
    if any(keyword.arg in _DATABASE_WRITTEN for keyword in column.call.keywords):
        return True
    return any(
        isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", None)) in _DATABASE_WRITTEN_CALLS
        for node in ast.walk(column.call)
    )


def check(files: list[Path]) -> list[Violation]:
    """Flag columns of the scanned table modules that no app code reads, or none writes."""
    roots = {root for f in files if (root := app_root_of(f)) is not None}
    scanned = {f.resolve() for f in files}
    violations: list[Violation] = []
    for root in roots:
        index = load(root)
        columns = [c for c in table_columns(index) if c.path.resolve() in scanned]
        if not columns:
            continue
        usage = Usage(index)
        served = set().union(*response_properties(root.parent / "openapi.json").values())
        for column in columns:
            if is_cli_owned(column):
                continue
            if is_leaving(column):
                if usage.reaches(column, usage.reads) or usage.reaches(column, usage.writes):
                    violations.append(
                        Violation(
                            path=column.path,
                            line=column.line,
                            detail=f"{column.owner}.{column.name} is leaving() but app/ still uses it",
                            fix="stop using the column, or keep it and drop leaving()",
                        )
                    )
                continue
            unread = not (
                usage.reaches(column, usage.reads)
                or column.name in served
                or is_recorded_fact(column)
                or _is_half_of_a_key(column, index.trees[column.path])
            )
            unwritten = not (usage.reaches(column, usage.writes) or _written_by_database(column))
            if unread or unwritten:
                missing = " or ".join(
                    word for word, absent in (("read", unread), ("written", unwritten)) if absent
                )
                violations.append(
                    Violation(
                        path=column.path,
                        line=column.line,
                        detail=f"{column.owner}.{column.name} is never {missing} in app/",
                        fix="delete the column: its migration entry, model field and repository code",
                    )
                )
    return violations
