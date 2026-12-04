"""The memory engine's models: the embedder (OpenAI on GAIA Cloud, local on self-host) and the local reranker.

active_model() names the embedder in use, with its vector size, collection suffix
and the similarity thresholds calibrated to it; every embed goes through
embed_batch or embed_query, every rerank through rerank. Local models load once
per process on first use; fastembed is CPU-bound, so it runs in a thread.
"""

import asyncio
from collections.abc import Awaitable
from pathlib import Path
import threading
import time
from typing import TypeVar, cast

from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder
import httpx

from app.config.settings import settings
from app.constants.memory import (
    BAKED_MODELS_DIR,
    HOSTED_EMBEDDING_MODEL,
    INTERACTIVE_EMBEDDING_TIMEOUT_SECONDS,
    LOCAL_EMBEDDING_BATCH_TEXTS,
    LOCAL_EMBEDDING_MODEL,
    MODEL_CACHE_DIR,
    ONNX_ENABLE_CPU_MEM_ARENA,
    ONNX_INTRA_OP_THREADS,
    RERANKER_MODEL_NAME,
    EmbeddingModel,
)
from app.memory import hosted_embeddings
from shared.py.wide_events import log

_T = TypeVar("_T")

_local_model: TextEmbedding | None = None
_local_model_lock = threading.Lock()
_reranker: TextCrossEncoder | None = None
_reranker_lock = threading.Lock()

# What an interactive embed raises when it fails fast; recall degrades on exactly these.
FAIL_FAST_ERRORS: tuple[type[Exception], ...] = (
    httpx.HTTPError,
    TimeoutError,
    hosted_embeddings.HostedEmbeddingError,
)


def active_model() -> EmbeddingModel:
    """Return the embedder this deployment's memory vectors are written and searched with."""
    if settings.deployment.hosted_embeddings:
        return HOSTED_EMBEDDING_MODEL
    return LOCAL_EMBEDDING_MODEL


def _baked_model_path(model_name: str) -> str | None:
    """Return the image-baked directory for this model, or None when it must come from the cache."""
    if BAKED_MODELS_DIR is None:
        return None
    path = Path(BAKED_MODELS_DIR) / model_name
    return str(path) if path.is_dir() else None


def _get_local_model() -> TextEmbedding:
    """Return the process's local embedding model, loading it on first call."""
    global _local_model
    if _local_model is None:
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
    if _reranker is None:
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
            query, documents, batch_size=LOCAL_EMBEDDING_BATCH_TEXTS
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


async def _observed(
    operation: str, model: str, count: int, awaitable: Awaitable[_T], *, interactive: bool
) -> _T:
    """Await an embed; record an unhandled failure at error level and re-raise.

    An interactive fail-fast error is recall's to report: it degrades and logs a
    warning, so recording an error here would page Sentry for a handled timeout.
    """
    started = time.perf_counter()
    try:
        if interactive:
            async with asyncio.timeout(INTERACTIVE_EMBEDDING_TIMEOUT_SECONDS):
                return await awaitable
        return await awaitable
    except Exception as exc:
        if interactive and isinstance(exc, FAIL_FAST_ERRORS):
            raise
        log.error(
            "memory_embedding_failed",
            operation=operation,
            model=model,
            batch_size=count,
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            error_type=type(exc).__name__,
            error=str(exc),
        )
        raise


async def embed_batch(texts: list[str]) -> list[list[float]]:
    """Embed passage texts for storage, in input order."""
    if not texts:
        return []
    if settings.deployment.hosted_embeddings:
        return await _observed(
            "embed",
            active_model().name,
            len(texts),
            hosted_embeddings.embed_documents(texts),
            interactive=False,
        )
    return await _observed(
        "embed",
        active_model().name,
        len(texts),
        asyncio.to_thread(embed_local_sync, texts),
        interactive=False,
    )


async def embed_query(text: str, *, interactive: bool = False) -> list[float]:
    """Embed one search query; interactive (recall on a user's turn) gives up after a few seconds.

    A local first call may still be loading the weights in its thread when the
    turn gives up; the load finishes in the background for later turns.
    """
    if settings.deployment.hosted_embeddings:
        return await _observed(
            "embed_query",
            active_model().name,
            1,
            hosted_embeddings.embed_query(text),
            interactive=interactive,
        )
    return await _observed(
        "embed_query",
        active_model().name,
        1,
        asyncio.to_thread(embed_local_query_sync, text),
        interactive=interactive,
    )


async def rerank(query: str, documents: list[str], *, interactive: bool = False) -> list[float]:
    """Return relevance scores for documents, aligned with input order; interactive gives up at the deadline."""
    if not documents:
        return []
    return await _observed(
        "rerank",
        RERANKER_MODEL_NAME,
        len(documents),
        asyncio.to_thread(rerank_local_sync, query, documents),
        interactive=interactive,
    )
