"""The embedder every vector store uses (OpenAI on GAIA Cloud, local on self-host) and the memory reranker.

active_model() names the embedder in use, with its vector size, collection suffix
and the similarity thresholds calibrated to it; every embed goes through
embed_batch or embed_query, every rerank through rerank. Local models load once
in app.embeddings.local; fastembed is CPU-bound, so it runs in a thread.
"""

import asyncio
from collections.abc import Awaitable
import time
from typing import TypeVar

import httpx

from app.config.settings import settings
from app.constants.memory import (
    HOSTED_EMBEDDING_MODEL,
    INTERACTIVE_EMBEDDING_TIMEOUT_SECONDS,
    LOCAL_EMBEDDING_MODEL,
    RERANKER_MODEL_NAME,
    EmbeddingModel,
)
from app.embeddings import hosted
from app.embeddings.local import embed_local_query_sync, embed_local_sync, rerank_local_sync
from shared.py.wide_events import log

_T = TypeVar("_T")

# What an interactive embed raises when it fails fast; recall degrades on exactly these.
FAIL_FAST_ERRORS: tuple[type[Exception], ...] = (
    httpx.HTTPError,
    TimeoutError,
    hosted.HostedEmbeddingError,
)


def active_model() -> EmbeddingModel:
    """Return the embedder this deployment's memory vectors are written and searched with."""
    if settings.deployment.hosted_embeddings:
        return HOSTED_EMBEDDING_MODEL
    return LOCAL_EMBEDDING_MODEL


async def _observed(
    operation: str, model: str, count: int, awaitable: Awaitable[_T], *, interactive: bool = False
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
            hosted.embed_documents(texts),
        )
    return await _observed(
        "embed",
        active_model().name,
        len(texts),
        asyncio.to_thread(embed_local_sync, texts),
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
            hosted.embed_query(text),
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
