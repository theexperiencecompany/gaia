"""The stub's OpenAI embeddings route.

uv run --frozen --isolated --only-group harness pytest tools/llm-stub -q
"""

from __future__ import annotations

import math
from pathlib import Path
import sys
from typing import cast

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from embeddings import EmbeddingsRequestError, build_embeddings_response

DIMS = 64


def _vectors(inputs: object, dims: int = DIMS) -> list[list[float]]:
    body = build_embeddings_response({"model": "m", "input": inputs, "dimensions": dims})
    data = cast("list[dict[str, list[float]]]", body["data"])
    return [item["embedding"] for item in data]


def test_the_same_token_array_always_gets_the_same_unit_vector() -> None:
    (first,) = _vectors([[101, 102, 103]])
    (second,) = _vectors([[101, 102, 103]])
    assert first == second
    assert len(first) == DIMS
    assert math.isclose(math.sqrt(sum(v * v for v in first)), 1.0)


def test_different_inputs_get_different_vectors_in_input_order() -> None:
    a, b = _vectors([[1, 2], [3, 4]])
    assert a != b
    assert _vectors([[3, 4]]) == [b]


def test_a_plain_string_input_is_embedded_as_one_text() -> None:
    assert len(_vectors("hello")) == 1


def test_a_width_larger_than_one_digest_is_filled() -> None:
    (vector,) = _vectors("x", 1536)
    assert len(vector) == 1536


@pytest.mark.parametrize(
    "body",
    [
        {"input": "x"},
        {"input": [[]], "dimensions": 8},
        {"input": 42, "dimensions": 8},
        {"input": ["ok", 7], "dimensions": 8},
        {"input": [["not", "tokens"]], "dimensions": 8},
        {"input": [[True]], "dimensions": 8},
    ],
)
def test_a_request_the_stub_cannot_answer_fails_loud(body: dict[str, object]) -> None:
    with pytest.raises(EmbeddingsRequestError):
        build_embeddings_response(body)
