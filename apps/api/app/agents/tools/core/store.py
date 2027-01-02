import asyncio
from collections.abc import Sequence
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
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider
from app.embeddings.engine import shared_query_embedding
from app.services.llm_attribution import CallSubject
from app.services.llm_metering import CallOwner, TokenUsage, recorded_call
from shared.py.retry import RetryPolicy, is_retryable_status, retrying
from shared.py.wide_events import log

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

    The query embed survives a rate-limit or server blip, and everyone asking about the same words
    shares one call: a turn's searches, and the prep that starts it before they need it.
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

    @override
    async def aembed_query(
        self,
        text: str,
        *,
        task_type: str | None = None,
        title: str | None = None,
        output_dimensionality: int | None = None,
    ) -> list[float]:
        """Embed text, resending a transient failure under the embed-query retry policy."""
        if task_type or title or output_dimensionality:
            return await self._embed_query(text, task_type, title, output_dimensionality)
        # Shielded: a search that gives up leaves the call for the others.
        return await asyncio.shield(shared_query_embedding(self.model, text, self._embed_query))

    def start_query(self, text: str) -> None:
        """Begin the embed a later aembed_query of the same text will share; a failure is reported once, there."""
        shared_query_embedding(self.model, text, self._embed_query)

    async def _embed_query(
        self,
        text: str,
        task_type: str | None = None,
        title: str | None = None,
        output_dimensionality: int | None = None,
    ) -> list[float]:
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


@lazy_provider(
    name=CATALOG_EMBEDDINGS_PROVIDER,
    required_keys=[],
    strategy=MissingKeyStrategy.WARN,
    auto_initialize=False,
)
def init_embeddings() -> HostedEmbeddings | RetryingGeminiEmbeddings | FastEmbedEmbeddings:
    """The tool and trigger catalog's embeddings: the stub under sim, Gemini with a Google key, else local fastembed."""
    if settings.GAIA_SIM_MODE:
        return HostedEmbeddings()
    if settings.GOOGLE_API_KEY:
        return RetryingGeminiEmbeddings(model=GEMINI_EMBEDDING_MODEL)
    return FastEmbedEmbeddings()
