import asyncio
from collections.abc import Sequence
import time
from typing import override

from google.genai.errors import APIError
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_google_genai.embeddings import _DEFAULT_BATCH_SIZE

from app.agents.tools.core.hosted_embeddings import HostedEmbeddings
from app.agents.tools.core.local_embeddings import FastEmbedEmbeddings
from app.config.settings import settings
from app.constants.catalog import (
    CATALOG_EMBEDDINGS_PROVIDER,
    GEMINI_EMBED_QUERY_RETRIES,
    GEMINI_EMBED_QUERY_RETRY_MAX_SECONDS,
    GEMINI_EMBED_QUERY_RETRY_MIN_SECONDS,
    GEMINI_EMBEDDING_MODEL,
)
from app.constants.llm_ledger import EMBEDDING_LABEL, LlmJob
from app.constants.log_tags import LogTag
from app.constants.memory import QUERY_EMBEDDING_TTL_SECONDS
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider, providers
from app.embeddings import hosted
from app.services.llm_attribution import CallSubject
from app.services.llm_metering import CallOwner, TokenUsage, recorded_call
from shared.py.retry import RetryPolicy, is_retryable_status, retrying
from shared.py.wide_events import log

_CatalogQueryKey = tuple[str, str, str | None, str | None, int | None]
#: (model, text, task_type, title, output_dimensionality) -> (started, in-flight or fresh task).
_catalog_queries: dict[_CatalogQueryKey, tuple[float, asyncio.Task[list[float]]]] = {}


def _settle_catalog_query(key: _CatalogQueryKey, task: asyncio.Task[list[float]]) -> None:
    """Drop a failed catalog query embedding so the next caller retries it."""
    if task.cancelled() or (error := task.exception()) is None:
        return
    _catalog_queries.pop(key, None)
    log.warning("Catalog query embedding failed", error=str(error), error_type=type(error).__name__)


def _shared_catalog_query(
    embeddings: "RetryingGeminiEmbeddings",
    text: str,
    task_type: str | None,
    title: str | None,
    output_dimensionality: int | None,
) -> asyncio.Task[list[float]]:
    """Return a shared task embedding text for this Gemini model, started unless fresh or in flight."""
    now = time.monotonic()
    for stale in [
        known
        for known, (started, _) in _catalog_queries.items()
        if now - started > QUERY_EMBEDDING_TTL_SECONDS
    ]:
        del _catalog_queries[stale]
    key: _CatalogQueryKey = (embeddings.model, text, task_type, title, output_dimensionality)
    if (entry := _catalog_queries.get(key)) is not None:
        return entry[1]
    task = asyncio.create_task(
        embeddings._embed_query_uncached(
            text,
            task_type=task_type,
            title=title,
            output_dimensionality=output_dimensionality,
        )
    )
    task.add_done_callback(lambda done: _settle_catalog_query(key, done))
    _catalog_queries[key] = (now, task)
    return task


def start_catalog_query_embedding(text: str) -> None:
    """Begin the catalog's Gemini query embedding at message arrival so knowledge/tool search reuses it.

    A no-op when HostedEmbeddings is active, because start_query_embedding already started
    the shared hosted query task that HostedEmbeddings.aembed_query awaits.
    """
    if not text.strip() or not providers.is_initialized(CATALOG_EMBEDDINGS_PROVIDER):
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    embeddings = providers.get(CATALOG_EMBEDDINGS_PROVIDER)
    if isinstance(embeddings, RetryingGeminiEmbeddings):
        _shared_catalog_query(embeddings, text, None, None, None)


_EMBED_QUERY_RETRY = RetryPolicy(
    retries=GEMINI_EMBED_QUERY_RETRIES,
    min_s=GEMINI_EMBED_QUERY_RETRY_MIN_SECONDS,
    max_s=GEMINI_EMBED_QUERY_RETRY_MAX_SECONDS,
)


def _is_transient_embed_error(error: BaseException) -> bool:
    """Whether Gemini answered with a status a resend may pass (429, 408, 5xx); langchain wraps it."""
    cause = error.__cause__
    return isinstance(cause, APIError) and is_retryable_status(cause.code)


def _log_embed_retry(attempt: int, error: BaseException) -> None:
    log.warning(
        f"{LogTag.VECTOR} Gemini query embed failed, retrying",
        attempt=attempt,
        error_type=type(error).__name__,
        error=str(error),
    )


#: Gemini reports no usage for an embedding; its own guide puts a token at about four characters.
_CHARS_PER_TOKEN = 4


def _estimated_usage(texts: Sequence[str]) -> TokenUsage:
    return TokenUsage(
        input_tokens=max(1, sum(map(len, texts)) // _CHARS_PER_TOKEN),
        output_tokens=0,
        cached_tokens=0,
        reasoning_tokens=0,
    )


class RetryingGeminiEmbeddings(GoogleGenerativeAIEmbeddings):
    """Gemini embeddings that write a ledger row per call, on token counts estimated from the text.

    The query embed survives a rate-limit or server blip.
    """

    @override
    async def aembed_documents(
        self,
        texts: list[str],
        *,
        batch_size: int = _DEFAULT_BATCH_SIZE,
        task_type: str | None = None,
        titles: list[str] | None = None,
        output_dimensionality: int | None = None,
    ) -> list[list[float]]:
        """Embed the catalog's texts: indexing work, for no one user."""
        async with recorded_call(
            self.model, CallSubject(EMBEDDING_LABEL), owner=CallOwner(job=LlmJob.INDEXING)
        ) as answer:
            vectors = await super().aembed_documents(
                texts,
                batch_size=batch_size,
                task_type=task_type,
                titles=titles,
                output_dimensionality=output_dimensionality,
            )
            answer.usage, answer.estimated = _estimated_usage(texts), True
        return vectors

    async def _embed_query_uncached(
        self,
        text: str,
        *,
        task_type: str | None = None,
        title: str | None = None,
        output_dimensionality: int | None = None,
    ) -> list[float]:
        """Embed text once (with transient retry), writing a ledger row on estimated usage."""
        embed_once = super().aembed_query

        async def embed() -> list[float]:
            async with recorded_call(self.model, CallSubject(EMBEDDING_LABEL)) as answer:
                vector = await embed_once(
                    text,
                    task_type=task_type,
                    title=title,
                    output_dimensionality=output_dimensionality,
                )
                answer.usage, answer.estimated = _estimated_usage([text]), True
            return vector

        return await retrying(_EMBED_QUERY_RETRY, _is_transient_embed_error, _log_embed_retry)(
            embed
        )

    @override
    async def aembed_query(
        self,
        text: str,
        *,
        task_type: str | None = None,
        title: str | None = None,
        output_dimensionality: int | None = None,
    ) -> list[float]:
        """Embed text, sharing an in-flight or fresh call within QUERY_EMBEDDING_TTL_SECONDS."""
        return await asyncio.shield(
            _shared_catalog_query(self, text, task_type, title, output_dimensionality)
        )


@lazy_provider(
    name=CATALOG_EMBEDDINGS_PROVIDER,
    required_keys=[],
    strategy=MissingKeyStrategy.WARN,
    auto_initialize=False,
)
def init_embeddings() -> HostedEmbeddings | RetryingGeminiEmbeddings | FastEmbedEmbeddings:
    """The catalog's embeddings: hosted OpenAI when enabled and configured (or under sim), Gemini with a Google key, else local fastembed."""
    if settings.GAIA_SIM_MODE or (settings.deployment.hosted_embeddings and hosted.configured()):
        return HostedEmbeddings()
    if settings.GOOGLE_API_KEY:
        return RetryingGeminiEmbeddings(model=GEMINI_EMBEDDING_MODEL)
    return FastEmbedEmbeddings()
