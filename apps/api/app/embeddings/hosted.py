"""Embeddings from OpenAI's hosted model — no CPU of ours.

text-embedding-3-small was chosen on 2026-11-15 by the retrieval A/B
(scripts/memory_benchmark/embedding_ab.py): best of the hosted candidates on the
GAIA probes, significantly ahead of the local stack on LongMemEval, and 193ms
p50 / 306ms p95 for one query from the prod host.
"""

import asyncio
from collections.abc import Sequence
from typing import Final, TypeAlias

import httpx
from pydantic import BaseModel
import tiktoken

from app.config.settings import settings
from app.constants.llm import SIM_STUB_API_KEY, SIM_STUB_BASE_URL
from app.constants.llm_ledger import EMBEDDING_LABEL, LlmJob
from app.constants.memory import (
    HOSTED_EMBEDDING_BATCH_TEXTS,
    HOSTED_EMBEDDING_MAX_INPUT_TOKENS,
    HOSTED_EMBEDDING_MAX_REQUEST_TOKENS,
    HOSTED_EMBEDDING_MODEL,
    HOSTED_EMBEDDING_RETRIES,
    HOSTED_EMBEDDING_TIMEOUT_SECONDS,
    MEMORY_VECTOR_MODEL,
)
from app.constants.providers import CredentialProviderName
from app.services.llm_attribution import CallSubject
from app.services.llm_metering import CallOwner, TokenUsage, recorded_call
from app.services.providers.provider_credentials_service import is_usable, resolved_config
from app.utils.openai_http import openai_http_client

_OPENAI_BASE_URL: Final = "https://api.openai.com/v1"
_RETRYABLE: Final = frozenset({429, 500, 502, 503, 504})
_ERROR_BODY_CHARS: Final = 300


class HostedEmbeddingError(RuntimeError):
    """OpenAI refused or failed an embedding request."""


class _Embedding(BaseModel):
    index: int
    embedding: list[float]


class _EmbeddingsUsage(BaseModel):
    prompt_tokens: int = 0


class _EmbeddingsResponse(BaseModel):
    data: list[_Embedding]
    usage: _EmbeddingsUsage = _EmbeddingsUsage()


_clients: dict[asyncio.AbstractEventLoop, httpx.AsyncClient] = {}


def _api_key() -> str | None:
    """Return the key to embed with: the scripted stub's under sim, else a usable OpenAI key."""
    if settings.GAIA_SIM_MODE:
        return SIM_STUB_API_KEY
    config = resolved_config(CredentialProviderName.OPENAI)
    return config.api_key if config and is_usable(CredentialProviderName.OPENAI, config) else None


def _base_url() -> str:
    if settings.GAIA_SIM_MODE:
        return settings.OPENROUTER_BASE_URL or SIM_STUB_BASE_URL
    return _OPENAI_BASE_URL


def configured() -> bool:
    """Whether there is a key to embed with."""
    return _api_key() is not None


def _client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or client.is_closed:
        api_key = _api_key()
        if api_key is None:
            raise HostedEmbeddingError("OpenAI is not configured")
        client = openai_http_client(
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=HOSTED_EMBEDDING_TIMEOUT_SECONDS,
        )
        _clients[loop] = client
    return client


#: A text or its token array; OpenAI takes either, never both in one request.
_Input: TypeAlias = str | list[int]


def _fit(text: str) -> _Input:
    """Return a text that fits the model's input limit as it is, else its tokens cut to the limit."""
    # A token is at least one byte. Tokenizing every text would keep a ~45 MB vocabulary resident.
    if len(text.encode()) <= HOSTED_EMBEDDING_MAX_INPUT_TOKENS:
        return text
    tokens = tiktoken.encoding_for_model(MEMORY_VECTOR_MODEL).encode_ordinary(text)
    return tokens[:HOSTED_EMBEDDING_MAX_INPUT_TOKENS]


def _most_tokens(fitted: _Input) -> int:
    """Return the most tokens an input can be: its own count, or a text's length in bytes."""
    return len(fitted.encode()) if isinstance(fitted, str) else len(fitted)


def _batches(texts: Sequence[str]) -> list[list[_Input]]:
    """Group fitted inputs in order, each batch of one kind and under one request's input and token caps."""
    batches: list[list[_Input]] = []
    batch: list[_Input] = []
    batch_tokens = 0
    for fitted in map(_fit, texts):
        tokens = _most_tokens(fitted)
        if batch and (
            len(batch) == HOSTED_EMBEDDING_BATCH_TEXTS
            or batch_tokens + tokens > HOSTED_EMBEDDING_MAX_REQUEST_TOKENS
            or isinstance(batch[0], str) != isinstance(fitted, str)
        ):
            batches.append(batch)
            batch = []
            batch_tokens = 0
        batch.append(fitted)
        batch_tokens += tokens
    if batch:
        batches.append(batch)
    return batches


class _RetryableStatusError(HostedEmbeddingError):
    """OpenAI answered with a status a resend may pass."""


async def _request(inputs: list[_Input], job: LlmJob | None) -> list[list[float]]:
    """Make one request, recorded in the ledger and never charged to the user."""
    # Ahead of the recorded call: with no key there is no request to record.
    client = _client()
    async with recorded_call(
        MEMORY_VECTOR_MODEL, CallSubject(EMBEDDING_LABEL), owner=CallOwner(job=job)
    ) as answer:
        response = await client.post(
            f"{_base_url().rstrip('/')}/embeddings",
            json={
                "model": MEMORY_VECTOR_MODEL,
                "input": inputs,
                "dimensions": HOSTED_EMBEDDING_MODEL.dims,
            },
        )
        if response.is_error:
            refused = (
                _RetryableStatusError
                if response.status_code in _RETRYABLE
                else HostedEmbeddingError
            )
            raise refused(
                f"{MEMORY_VECTOR_MODEL}: HTTP {response.status_code} "
                f"{response.text[:_ERROR_BODY_CHARS]}"
            )
        body = _EmbeddingsResponse.model_validate_json(response.content)
        answer.usage = TokenUsage(
            input_tokens=body.usage.prompt_tokens,
            output_tokens=0,
            cached_tokens=0,
            reasoning_tokens=0,
        )
        if len(body.data) != len(inputs):
            raise HostedEmbeddingError(
                f"{MEMORY_VECTOR_MODEL}: {len(body.data)} vectors for {len(inputs)} texts"
            )
    return [item.embedding for item in sorted(body.data, key=lambda item: item.index)]


async def _embed(
    inputs: list[_Input], *, retries: int, job: LlmJob | None = None
) -> list[list[float]]:
    """Retry transport errors and retryable statuses with backoff; the last try stands."""
    for attempt in range(retries):
        try:
            return await _request(inputs, job)
        except (httpx.TransportError, _RetryableStatusError):
            await asyncio.sleep(2**attempt)
    return await _request(inputs, job)


async def embed_documents(texts: Sequence[str]) -> list[list[float]]:
    """Embed memory contents for storage, retried, in the input's order."""
    # A canvas can run to megabytes; tokenizing it on the loop would stall every other request.
    batches = await asyncio.to_thread(_batches, texts)
    results = await asyncio.gather(
        *(_embed(batch, retries=HOSTED_EMBEDDING_RETRIES, job=LlmJob.INDEXING) for batch in batches)
    )
    return [vector for result in results for vector in result]


async def embed_query(text: str) -> list[float]:
    """Embed one query on the reply path: no retry, the caller's budget bounds it."""
    (vector,) = await _embed([await asyncio.to_thread(_fit, text)], retries=0)
    return vector
