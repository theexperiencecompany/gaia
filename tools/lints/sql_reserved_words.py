"""A column named after a Postgres reserved word is quoted in every raw SQL fragment that names it.

A table model's CheckConstraint, text() index expression or postgresql_where predicate reaches
Postgres verbatim. A column like end or order is legal (SQLAlchemy quotes it in the DDL it builds)
but the raw fragment is not quoted for it, so the CHECK fails to parse on the first create_all or
migration. columns.py's _identifier() quotes a name exactly where Postgres needs it.
"""

from __future__ import annotations

import ast
from pathlib import Path
import re

from _common import Violation
from _schema_index import explicit_column_name

RULE = "sql-reserved-words"
WHY = "a reserved-word column left unquoted in raw SQL makes the CHECK or index fail to parse in Postgres"
DOC = "tools/lints/README.md#sql-reserved-words"

#: Postgres's reserved key words (the "reserved" column of the SQL key words appendix).
POSTGRES_RESERVED = frozenset(
    [
        "all",
        "analyse",
        "analyze",
        "and",
        "any",
        "array",
        "as",
        "asc",
        "asymmetric",
        "authorization",
        "between",
        "binary",
        "both",
        "case",
        "cast",
        "check",
        "collate",
        "column",
        "constraint",
        "create",
        "cross",
        "current_catalog",
        "current_date",
        "current_role",
        "current_schema",
        "current_time",
        "current_timestamp",
        "current_user",
        "default",
        "deferrable",
        "desc",
        "distinct",
        "do",
        "else",
        "end",
        "except",
        "false",
        "fetch",
        "for",
        "foreign",
        "freeze",
        "from",
        "full",
        "grant",
        "group",
        "having",
        "ilike",
        "in",
        "initially",
        "inner",
        "intersect",
        "into",
        "is",
        "isnull",
        "join",
        "leading",
        "left",
        "like",
        "limit",
        "localtime",
        "localtimestamp",
        "natural",
        "new",
        "not",
        "notnull",
        "null",
        "of",
        "off",
        "offset",
        "old",
        "on",
        "only",
        "or",
        "order",
        "outer",
        "over",
        "overlaps",
        "placing",
        "primary",
        "references",
        "returning",
        "right",
        "select",
        "session_user",
        "similar",
        "some",
        "symmetric",
        "table",
        "then",
        "to",
        "trailing",
        "true",
        "union",
        "unique",
        "user",
        "using",
        "variadic",
        "verbose",
        "when",
        "where",
        "window",
        "with",
    ]
)

#: Calls whose string arguments are raw SQL handed to Postgres as written.
_SQL_CALLS = frozenset({"CheckConstraint", "text", "literal_column"})
_COLUMN_CALLS = frozenset({"mapped_column", "Column"})
_QUOTED = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"")
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else None


def _sql_call_names(tree: ast.Module) -> set[str]:
    """Names the module calls raw-SQL constructors by, aliases included (text as sql_text)."""
    names = set(_SQL_CALLS)
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            names.update(a.asname for a in node.names if a.asname and a.name in _SQL_CALLS)
    return names


def _reserved_columns(tree: ast.Module) -> set[str]:
    """Reserved-word column names the module declares, by attribute or explicit name."""
    columns: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            value = node.value
            if isinstance(value, ast.Call) and _call_name(value) in _COLUMN_CALLS:
                columns.add(node.target.id)
        if (
            isinstance(node, ast.Call)
            and _call_name(node) in _COLUMN_CALLS
            and (name := explicit_column_name(node))
        ):
            columns.add(name)
    return {column for column in columns if column.lower() in POSTGRES_RESERVED}


def _module_strings(tree: ast.Module) -> dict[str, str]:
    """Module-level NAME = "sql" constants, so text(NAME) is checked like text("sql")."""
    constants: dict[str, str] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = node.value.value
    return constants


def _sql_fragments(node: ast.expr, constants: dict[str, str]) -> list[str]:
    """Return the literal SQL an argument contributes; an f-string's interpolations contribute none."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [
            part.value
            for part in node.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        ]
    if isinstance(node, ast.Name) and node.id in constants:
        return [constants[node.id]]
    return []


def _unquoted(sql: str, reserved: set[str]) -> list[str]:
    bare = _QUOTED.sub(" ", sql)
    return [word for word in _WORD.findall(bare) if word in reserved]


def check(files: list[Path]) -> list[Violation]:
    """Flag reserved-word columns named bare in a CheckConstraint, text() or literal_column()."""
    violations: list[Violation] = []
    for path in files:
        source = path.read_text(encoding="utf-8")
        if "mapped_column" not in source and "Column(" not in source:
            continue
        tree = ast.parse(source)
        reserved = _reserved_columns(tree)
        if not reserved:
            continue
        sql_calls = _sql_call_names(tree)
        constants = _module_strings(tree)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _call_name(node) in sql_calls and node.args):
                continue
            for fragment in _sql_fragments(node.args[0], constants):
                violations.extend(
                    Violation(
                        path=path,
                        line=node.lineno,
                        detail=f"reserved-word column {word} is unquoted in raw SQL: {fragment!r}",
                        fix="build the fragment with columns._identifier(column) "
                        "(app/db/tables/columns.py), which quotes a reserved word",
                    )
                    for word in sorted(set(_unquoted(fragment, reserved)))
                )
    return violations
