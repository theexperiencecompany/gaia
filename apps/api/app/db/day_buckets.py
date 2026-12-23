"""Count rows per day of a window in SQL: the caller names the day boundaries, the database groups.

Boundaries are instants (each local midnight, then the midnight after the last day), so a
day's length and a DST shift are the caller's clock and never a time zone name in SQL.
"""

from collections.abc import Iterable, Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, SQLColumnExpression, func, literal

from app.db.typed_sql import typed_sql


def day_of(
    moment: SQLColumnExpression[datetime] | SQLColumnExpression[datetime | None],
    day_starts: Sequence[datetime],
) -> ColumnElement[int]:
    """Return the 1-based day of the window a moment falls on; 0 before it, past the last day after it."""
    return typed_sql(func.width_bucket(moment, literal(list(day_starts))))


def in_window(
    moment: SQLColumnExpression[datetime] | SQLColumnExpression[datetime | None],
    day_starts: Sequence[datetime],
) -> ColumnElement[bool]:
    """Return whether a moment falls on one of the window's days."""
    return (moment >= day_starts[0]) & (moment < day_starts[-1])


def per_day(counted: Iterable[tuple[int, int]], day_starts: Sequence[datetime]) -> list[int]:
    """Lay (day, count) pairs out as one count per day, zero where a day has none."""
    counts = [0] * (len(day_starts) - 1)
    for day, count in counted:
        counts[day - 1] = count
    return counts
