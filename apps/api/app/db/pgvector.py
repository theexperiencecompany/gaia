"""The pgvector expressions every Postgres-backed vector store shares."""

from collections.abc import Sequence
from typing import cast as typing_cast

from pgvector.sqlalchemy import Vector
from sqlalchemy import ColumnElement, Label, cast
from sqlalchemy.orm import InstrumentedAttribute

from app.constants.memory import EMBEDDING_MODELS, PASSAGE_VECTOR_DIMS

VectorColumn = InstrumentedAttribute[list[float]] | ColumnElement[list[float]]


def model_vector(
    column: InstrumentedAttribute[list[float]], model: str
) -> ColumnElement[list[float]]:
    """Cast a vector column to the model's size: what its HNSW index covers; a wrong size fails loud."""
    return cast(column, Vector(EMBEDDING_MODELS[model].dims))


def shortened(vector: Sequence[float]) -> list[float]:
    """Return a vector cut to a passage's size: these models put most of the meaning first."""
    return list(vector[:PASSAGE_VECTOR_DIMS])


def cosine_distance(column: VectorColumn, query: Sequence[float]) -> ColumnElement[float]:
    """Cosine distance of a vector column to the query, in [0, 2]; what an HNSW index orders by."""
    # pgvector's comparator is untyped; the expression is a float.
    distance = typing_cast("ColumnElement[float]", column.cosine_distance(list(query)))
    return distance


def cosine_similarity(column: VectorColumn, query: Sequence[float]) -> Label[float]:
    """Cosine similarity of a vector column to the query, labelled "similarity"."""
    return (1 - cosine_distance(column, query)).label("similarity")
