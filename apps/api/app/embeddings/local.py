"""The local embedding model and reranker (fastembed ONNX), loaded once per process on first use.

Needs no settings: the CI model prefetch and the image bake import it before any
deployment is configured. fastembed is CPU-bound, so callers run these in a thread.
"""

import ctypes
from pathlib import Path
import platform
import threading
import time
from typing import cast

from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder

from app.constants.memory import (
    BAKED_MODELS_DIR,
    LOCAL_EMBEDDING_BATCH_TEXTS,
    LOCAL_EMBEDDING_MODEL,
    MODEL_CACHE_DIR,
    ONNX_ENABLE_CPU_MEM_ARENA,
    ONNX_INTRA_OP_THREADS,
    RERANK_BATCH_TEXTS,
    RERANK_MAX_CHARS,
    RERANKER_MODEL_NAME,
)
from shared.py.wide_events import log

_local_model: TextEmbedding | None = None
_local_model_lock = threading.Lock()
_reranker: TextCrossEncoder | None = None
_reranker_lock = threading.Lock()


def _baked_model_path(model_name: str) -> str | None:
    """Return the image-baked directory for this model, or None when it must come from the cache."""
    if BAKED_MODELS_DIR is None:
        return None
    path = Path(BAKED_MODELS_DIR) / model_name
    return str(path) if path.is_dir() else None


def _return_freed_memory() -> None:
    """Hand back what a load allocated and freed: glibc keeps it otherwise, ~350 MB after the embedding model and ~20 MB after the reranker."""
    if platform.libc_ver()[0] == "glibc":
        # pragma: no mutate start — 0 or 1 byte left at the top, and None or "" for this process, are the same call
        ctypes.CDLL(None).malloc_trim(0)
        # pragma: no mutate end


def _get_local_model() -> TextEmbedding:
    """Return the process's local embedding model, loading it on first call."""
    global _local_model
    with _local_model_lock:
        if _local_model is None:
            started = time.perf_counter()
            baked_path = _baked_model_path(LOCAL_EMBEDDING_MODEL.name)
            _local_model = TextEmbedding(
                model_name=LOCAL_EMBEDDING_MODEL.name,
                cache_dir=MODEL_CACHE_DIR,
                specific_model_path=baked_path,
                threads=ONNX_INTRA_OP_THREADS,
                enable_cpu_mem_arena=ONNX_ENABLE_CPU_MEM_ARENA,
            )
            _return_freed_memory()
            log.info(
                "Loaded memory embedding model",
                model_name=LOCAL_EMBEDDING_MODEL.name,
                source="baked" if baked_path else "cache",
                duration_s=round(time.perf_counter() - started, 2),
            )
        return _local_model


def _get_reranker() -> TextCrossEncoder:
    """Return the process's reranker, loading it on first call."""
    global _reranker
    with _reranker_lock:
        if _reranker is None:
            started = time.perf_counter()
            baked_path = _baked_model_path(RERANKER_MODEL_NAME)
            _reranker = TextCrossEncoder(
                model_name=RERANKER_MODEL_NAME,
                cache_dir=MODEL_CACHE_DIR,
                specific_model_path=baked_path,
                threads=ONNX_INTRA_OP_THREADS,
                enable_cpu_mem_arena=ONNX_ENABLE_CPU_MEM_ARENA,
            )
            _return_freed_memory()
            log.info(
                "Loaded memory reranker model",
                model_name=RERANKER_MODEL_NAME,
                source="baked" if baked_path else "cache",
                duration_s=round(time.perf_counter() - started, 2),
            )
        return _reranker


def rerank_local_sync(query: str, documents: list[str]) -> list[float]:
    """Score documents against the query with the cross-encoder (CPU-bound; call from a thread)."""
    return [
        float(score)
        for score in _get_reranker().rerank(
            query[:RERANK_MAX_CHARS],
            [document[:RERANK_MAX_CHARS] for document in documents],
            batch_size=RERANK_BATCH_TEXTS,
        )
    ]


def embed_local_sync(texts: list[str]) -> list[list[float]]:
    """Embed passage texts with the local model (CPU-bound; call from a thread)."""
    return [
        vector.tolist()
        for vector in _get_local_model().embed(texts, batch_size=LOCAL_EMBEDDING_BATCH_TEXTS)
    ]


def embed_local_query_sync(text: str) -> list[float]:
    """Embed a query with the local model's retrieval instruction (CPU-bound).

    mxbai is asymmetric: query_embed prefixes the instruction that matches plain
    passage embeddings; using embed for queries degrades recall on paraphrases.
    """
    return cast(list[float], next(iter(_get_local_model().query_embed([text]))).tolist())
