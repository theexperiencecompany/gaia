from typing import override

from google.genai.errors import APIError
from langchain_google_genai import GoogleGenerativeAIEmbeddings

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
from app.constants.log_tags import LogTag
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider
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


class RetryingGeminiEmbeddings(GoogleGenerativeAIEmbeddings):
    """Gemini embeddings whose query embed survives a rate-limit or server blip."""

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
        embed = super().aembed_query
        return await retrying(_EMBED_QUERY_RETRY, _is_transient_embed_error, _log_embed_retry)(
            embed,
            text,
            task_type=task_type,
            title=title,
            output_dimensionality=output_dimensionality,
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
