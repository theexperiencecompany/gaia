"""What each model process loads its model with, and how it batches a call."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from app.constants.memory import (
    LOCAL_EMBEDDING_BATCH_TEXTS,
    LOCAL_EMBEDDING_MODEL,
    ONNX_ENABLE_CPU_MEM_ARENA,
    ONNX_INTRA_OP_THREADS,
    RERANK_BATCH_TEXTS,
)
from app.embeddings import embed_process, rerank_process


class _LengthTokenizer:
    """Encodes a pair as its document's length, padded to the batch's longest, so a score names its text."""

    def encode_batch(self, pairs: list[tuple[str, str]]) -> list[SimpleNamespace]:
        longest = max(len(document) for _, document in pairs)
        return [
            SimpleNamespace(
                ids=[len(document)] + [0] * longest,
                attention_mask=[1] * (longest + 1),
                type_ids=[len(query)] * (longest + 1),
            )
            for query, document in pairs
        ]


class _LengthSession:
    """Scores a pair as its document's length plus a hundredth of what its type ids carry."""

    def __init__(self, inputs: list[str]) -> None:
        self.inputs = inputs
        self.shapes: list[tuple[int, ...]] = []

    def get_inputs(self) -> list[SimpleNamespace]:
        return [SimpleNamespace(name=name) for name in self.inputs]

    def run(self, _outputs: None, feed: dict[str, Any]) -> list[Any]:
        assert sorted(feed) == sorted(self.inputs)
        assert all(tensor.dtype == np.int64 for tensor in feed.values())
        self.shapes.append(feed["input_ids"].shape)
        kinds = feed.get("token_type_ids", np.zeros_like(feed["input_ids"]))
        return [np.stack([feed["input_ids"][:, 0] + kinds[:, 0] / 100, kinds[:, 0]], axis=1)]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("inputs", "extra"),
    [
        (["input_ids", "attention_mask"], 0.0),
        (["input_ids", "attention_mask", "token_type_ids"], 0.05),
    ],
    ids=["without type ids", "with type ids"],
)
def test_scores_come_back_in_the_documents_order_from_batches_of_similar_length(
    monkeypatch: pytest.MonkeyPatch, inputs: list[str], extra: float
) -> None:
    session, model_dir = _LengthSession(inputs), Path("/models/jina")
    monkeypatch.setattr(rerank_process, "_session", {model_dir: session}.__getitem__)
    monkeypatch.setattr(rerank_process, "_tokenizer", {model_dir: _LengthTokenizer()}.__getitem__)
    lengths = [900, 3, 500, 4, 700, 5]
    score = rerank_process.load_reranker(model_dir)

    assert score({"query": "tea?!", "documents": ["x" * n for n in lengths]}) == pytest.approx(
        [n + extra for n in lengths]
    )
    assert session.shapes == [(RERANK_BATCH_TEXTS, 501), (2, 901)]


@pytest.mark.unit
def test_the_embedder_loads_with_the_onnx_limits_and_embeds_in_bounded_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fastembed's default 256 texts per pass materialized multi-GB activations (#918)."""
    loads: list[dict[str, object]] = []

    class Model:
        def __init__(self, **kwargs: object) -> None:
            loads.append(kwargs)

        def embed(self, texts: list[str], batch_size: int) -> list[Any]:
            assert batch_size == LOCAL_EMBEDDING_BATCH_TEXTS
            return [np.array([len(text), 0.0]) for text in texts]

        def query_embed(self, texts: list[str]) -> list[Any]:
            return [np.array([len(text), 1.0]) for text in texts]

    monkeypatch.setattr(embed_process, "TextEmbedding", Model)
    monkeypatch.setattr(embed_process, "MODEL_CACHE_DIR", "/cache")
    embed = embed_process.load_embedder("/models/mxbai")

    assert embed({"texts": ["ab", "c"], "as_queries": False}) == [[2.0, 0.0], [1.0, 0.0]]
    assert embed({"texts": ["ab"], "as_queries": True}) == [[2.0, 1.0]]
    assert loads == [
        {
            "model_name": LOCAL_EMBEDDING_MODEL.name,
            "cache_dir": "/cache",
            "specific_model_path": "/models/mxbai",
            "threads": ONNX_INTRA_OP_THREADS,
            "enable_cpu_mem_arena": ONNX_ENABLE_CPU_MEM_ARENA,
        }
    ]
