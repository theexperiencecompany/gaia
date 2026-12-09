"""The stub's OpenAI embeddings route: deterministic unit vectors, no model.

The caller names the width in ``dimensions``, so the API's own constant stays the
only owner of it; the vector is a pure function of the input.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct

DIGEST_BYTES = 32
FLOATS_PER_DIGEST = DIGEST_BYTES // 4


class EmbeddingsRequestError(ValueError):
    """The request cannot be embedded; the route answers it as a 400."""


def embed(item: object, dimensions: int) -> list[float]:
    """Derive a unit vector from the input's hash; equal inputs give equal vectors."""
    seed = json.dumps(item, separators=(",", ":")).encode()
    values: list[float] = []
    counter = 0
    while len(values) < dimensions:
        digest = hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
        values.extend(
            word / 2**31 - 1.0 for word in struct.unpack(f">{FLOATS_PER_DIGEST}I", digest)
        )
        counter += 1
    values = values[:dimensions]
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values]


def _is_embeddable(item: object) -> bool:
    if isinstance(item, str):
        return bool(item)
    return isinstance(item, list) and bool(item) and all(isinstance(token, int) for token in item)


def build_embeddings_response(body: dict[str, object]) -> dict[str, object]:
    """Answer an OpenAI embeddings request, one vector per input, in order."""
    dimensions = body.get("dimensions")
    if not isinstance(dimensions, int) or dimensions < 1:
        raise EmbeddingsRequestError(
            "dimensions is required: the stub has no model width of its own"
        )
    raw = body.get("input")
    inputs = raw if isinstance(raw, list) and raw and isinstance(raw[0], (list, str)) else [raw]
    if not all(_is_embeddable(item) for item in inputs):
        raise EmbeddingsRequestError(
            "input must be a non-empty string, token array, or list of them"
        )
    return {
        "object": "list",
        "model": body.get("model", "stub-embedding"),
        "data": [
            {"object": "embedding", "index": index, "embedding": embed(item, dimensions)}
            for index, item in enumerate(inputs)
        ],
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }
