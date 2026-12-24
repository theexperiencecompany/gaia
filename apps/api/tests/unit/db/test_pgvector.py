"""The pgvector expressions the Postgres vector stores share."""

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import ClauseElement

from app.constants.memory import (
    EMBEDDING_MODELS,
    HOSTED_EMBEDDING_MODEL,
    LOCAL_EMBEDDING_MODEL,
    PASSAGE_VECTOR_DIMS,
)
from app.db.pgvector import cosine_distance, cosine_similarity, model_vector, shortened
from app.db.tables.vectors import CanvasEmbedding


def _sql(expression: ClauseElement) -> str:
    compiled = expression.compile(dialect=postgresql.dialect())
    return " ".join(str(compiled).split())


def test_a_column_is_cast_to_the_size_of_the_model_it_was_embedded_with() -> None:
    for model in (HOSTED_EMBEDDING_MODEL, LOCAL_EMBEDDING_MODEL):
        cast = _sql(model_vector(CanvasEmbedding.embedding, model.name))

        assert (
            cast
            == f"CAST(canvas_embeddings.embedding AS VECTOR({EMBEDDING_MODELS[model.name].dims}))"
        )
    assert HOSTED_EMBEDDING_MODEL.dims != LOCAL_EMBEDDING_MODEL.dims


def test_an_unknown_model_fails_loudly() -> None:
    with pytest.raises(KeyError):
        model_vector(CanvasEmbedding.embedding, "no-such-model")


def test_distance_is_the_cosine_operator_against_the_query_vector() -> None:
    expression = cosine_distance(CanvasEmbedding.embedding, (0.5, 0.25))

    assert _sql(expression) == "canvas_embeddings.embedding <=> %(embedding_1)s"
    assert expression.compile().params == {"embedding_1": [0.5, 0.25]}


def test_similarity_is_one_minus_distance_labelled_similarity() -> None:
    expression = cosine_similarity(CanvasEmbedding.embedding, [0.5])

    assert _sql(expression) == "%(param_1)s - (canvas_embeddings.embedding <=> %(embedding_1)s)"
    assert expression.name == "similarity"
    assert expression.compile().params == {"param_1": 1, "embedding_1": [0.5]}


def test_a_passages_vector_is_the_start_of_the_whole_one() -> None:
    whole = [float(n) for n in range(PASSAGE_VECTOR_DIMS + 1)]

    assert shortened(whole) == whole[:-1]
    assert shortened([1.0, 2.0]) == [1.0, 2.0]
