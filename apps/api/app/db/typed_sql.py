"""Typing a SQL expression SQLAlchemy cannot type: func.*, and everything built from it, is Any."""

from typing import TypeVar, cast

from sqlalchemy import ColumnElement

T = TypeVar("T")


def typed_sql(expression: ColumnElement[object]) -> ColumnElement[T]:
    """Return expression unchanged, typed as the value its reader decodes."""
    return cast("ColumnElement[T]", expression)
