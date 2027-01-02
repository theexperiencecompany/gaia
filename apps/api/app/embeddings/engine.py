"""The embedder every vector store uses (OpenAI on GAIA Cloud, local on self-host) and the memory reranker.

active_model() names the embedder in use, with its vector size, collection suffix
and the similarity thresholds calibrated to it; every embed goes through
embed_batch or embed_query, every rerank through rerank. Local models run in
processes of their own (app.embeddings.local), waited on from a thread.
"""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
import time
from typing import TypeVar

import httpx

from app.config.settings import settings
from app.constants.memory import (
    HOSTED_EMBEDDING_MODEL,
    INTERACTIVE_EMBEDDING_TIMEOUT_SECONDS,
    LOCAL_EMBEDDING_MODEL,
    QUERY_EMBEDDING_TTL_SECONDS,
    RERANKER_MODEL_NAME,
    EmbeddingModel,
)
from app.embeddings import hosted
from app.embeddings.local import embed_local_query_sync, embed_local_sync, rerank_local_sync
from app.embeddings.model_process import ModelProcessError
from shared.py.wide_events import log

_T = TypeVar("_T")

# What an interactive embed raises when it fails fast; recall degrades on exactly these.
FAIL_FAST_ERRORS: tuple[type[Exception], ...] = (
    httpx.HTTPError,
    TimeoutError,
    hosted.HostedEmbeddingError,
    ModelProcessError,
)


#: (model, query text) -> (started, embedding task). An embedding depends on those two alone,
#: so concurrent and recent callers share one provider call.
_hosted_queries: dict[tuple[str, str], tuple[float, asyncio.Task[list[float]]]] = {}


def _settle_hosted_query(key: tuple[str, str], task: asyncio.Task[list[float]]) -> None:
    """Drop a failed embedding so it is not served past its failure, and report it."""
    if task.cancelled() or (error := task.exception()) is None:
        return
    _hosted_queries.pop(key, None)
    log.warning("Query embedding failed", error=str(error), error_type=type(error).__name__)


def shared_query_embedding(
    model: str, text: str, embed: Callable[[str], Coroutine[object, object, list[float]]]
) -> asyncio.Task[list[float]]:
    """Return the text's query embedding under model, started now unless one is in flight or fresh."""
    now = time.monotonic()
    key = (model, text)
    for stale in [
        known
        for known, (started, _) in _hosted_queries.items()
        if now - started > QUERY_EMBEDDING_TTL_SECONDS
    ]:
        del _hosted_queries[stale]
    if (entry := _hosted_queries.get(key)) is not None:
        return entry[1]
    task = asyncio.create_task(embed(text))
    task.add_done_callback(lambda done: _settle_hosted_query(key, done))
    _hosted_queries[key] = (now, task)
    return task


def _shared_hosted_query(text: str) -> asyncio.Task[list[float]]:
    return shared_query_embedding(HOSTED_EMBEDDING_MODEL.name, text, hosted.embed_query)


def start_query_embedding(text: str) -> None:
    """Begin embedding a turn's message now, so the recall that needs it finds it done or nearly."""
    if text.strip() and settings.deployment.hosted_embeddings and hosted.configured():
        _shared_hosted_query(text)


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

    A hosted query is shared by every same-text caller within the TTL, and a caller that
    gives up leaves it running for the others. A local first call may still be loading
    the weights when the turn gives up; the load finishes for later turns.
    """
    if settings.deployment.hosted_embeddings:
        return await _observed(
            "embed_query",
            active_model().name,
            1,
            asyncio.shield(_shared_hosted_query(text)),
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
