"""Retyping a SQL expression: most of func.* is Any, and ty keeps a ColumnElement[datetime] out of a ColumnElement[object]."""

from typing import TypeVar, cast

from sqlalchemy import ColumnElement

S = TypeVar("S")
T = TypeVar("T")


def typed_sql(expression: ColumnElement[S]) -> ColumnElement[T]:
    """Return expression unchanged, typed as the value its reader decodes."""
    return cast("ColumnElement[T]", expression)
