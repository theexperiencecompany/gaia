"""SQL for text[] columns updated with array operators, shared by the repositories that need it."""

from collections.abc import Sequence
from typing import TypeVar

from sqlalchemy import ARRAY, ColumnElement, Text, cast, column, func, literal, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import QueryableAttribute

from app.db.typed_sql import typed_sql

#: A text[] column, nullable or not.
TextArray = TypeVar("TextArray", list[str], list[str] | None)
TEXT_EMPTY_ARRAY = cast(literal("{}"), ARRAY(Text))


def appended_unique(
    array: QueryableAttribute[TextArray], values: Sequence[str]
) -> ColumnElement[TextArray]:
    """Return array with each of values it lacks appended in order."""
    # pragma: no mutate start — the alias name and the column's Text type never reach the result
    fresh = (
        func.unnest(cast(list(dict.fromkeys(values)), ARRAY(Text)))
        .table_valued(column("value", Text), with_ordinality="position")
        .render_derived("fresh")
    )
    # pragma: no mutate end
    # unnest already yields array order; ordering by position states it.
    in_order = aggregate_order_by(fresh.c.value, fresh.c.position)  # pragma: no mutate
    missing = (
        select(
            func.coalesce(
                func.array_agg(in_order),
                TEXT_EMPTY_ARRAY,
            )
        )
        .where(func.coalesce(~array.any(fresh.c.value), True))
        .scalar_subquery()
    )
    return typed_sql(func.array_cat(array, missing))
