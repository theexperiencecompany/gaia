"""Finding the few rows that lack something among all the rows that have it."""

from typing import TypeVar

from sqlalchemy import CTE, Select

K = TypeVar("K")


def found_first(keys: Select[tuple[K]]) -> CTE:
    """Find the keys before the page is sorted and cut.

    With ORDER BY id LIMIT over the anti-join, Postgres expects a page of gaps early and walks the
    table in id order, one random page a row; with no gaps it walks it all.
    """
    return keys.cte("gaps").prefix_with("MATERIALIZED", dialect="postgresql")
