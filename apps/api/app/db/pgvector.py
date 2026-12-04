"""The pgvector expressions every Postgres-backed vector store shares."""

from collections.abc import Sequence

from sqlalchemy import ColumnElement, Label
from sqlalchemy.orm import InstrumentedAttribute


def cosine_similarity(
    column: InstrumentedAttribute[list[float]], query: Sequence[float]
) -> Label[float]:
    """Cosine similarity of a vector column to the query, labelled "similarity"."""
    # pgvector's comparator is untyped; the expression is a float, cosine distance in [0, 2].
    distance: ColumnElement[float] = column.cosine_distance(list(query))
    return (1 - distance).label("similarity")
