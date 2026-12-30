"""The local embedding model and reranker, each in a process of its own from its first use.

Needs no settings: the CI model prefetch imports it before any deployment is configured.
A call blocks until the model answers, so callers run these in a thread.
"""

from pathlib import Path
from typing import cast

from huggingface_hub import snapshot_download

from app.constants.memory import (
    BAKED_MODELS_DIR,
    LOCAL_EMBEDDING_MODEL,
    MODEL_CACHE_DIR,
    MODEL_PROCESS_IDLE_TIMEOUT_S,
    MODEL_PYTHON,
    RERANK_MAX_CHARS,
    RERANKER_MODEL_NAME,
    RERANKER_MODEL_REVISION,
)
from app.embeddings.model_process import ModelProcess


def _baked_model_path(model_name: str) -> str | None:
    """Return the image-baked directory for this model, or None when it must come from the cache."""
    if BAKED_MODELS_DIR is None:
        return None
    path = Path(BAKED_MODELS_DIR) / model_name
    return str(path) if path.is_dir() else None


def _embed_command() -> list[str]:
    baked = _baked_model_path(LOCAL_EMBEDDING_MODEL.name)
    return [MODEL_PYTHON, "-m", "app.embeddings.embed_process", *([baked] if baked else [])]


def _rerank_command() -> list[str]:
    model_dir = _baked_model_path(RERANKER_MODEL_NAME) or snapshot_download(
        RERANKER_MODEL_NAME,
        revision=RERANKER_MODEL_REVISION,
        cache_dir=MODEL_CACHE_DIR,
        allow_patterns=["*.json", "onnx/model.onnx"],
    )
    return [MODEL_PYTHON, "-m", "app.embeddings.rerank_process", model_dir]


_embedder = ModelProcess("embedding", _embed_command, idle_timeout_s=MODEL_PROCESS_IDLE_TIMEOUT_S)
_reranker = ModelProcess("reranker", _rerank_command, idle_timeout_s=MODEL_PROCESS_IDLE_TIMEOUT_S)


def rerank_local_sync(query: str, documents: list[str]) -> list[float]:
    """Score documents against the query with the cross-encoder, in their order."""
    scores = _reranker.call(
        {
            "query": query[:RERANK_MAX_CHARS],
            "documents": [document[:RERANK_MAX_CHARS] for document in documents],
        }
    )
    return cast(list[float], scores)


def embed_local_sync(texts: list[str]) -> list[list[float]]:
    """Embed passage texts with the local model."""
    return cast(list[list[float]], _embedder.call({"texts": list(texts), "as_queries": False}))


def embed_local_query_sync(text: str) -> list[float]:
    """Embed a query with the local model's retrieval instruction, which its passages go without."""
    vectors = _embedder.call({"texts": [text], "as_queries": True})
    return cast(list[list[float]], vectors)[0]
