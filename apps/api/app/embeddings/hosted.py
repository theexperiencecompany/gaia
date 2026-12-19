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
from app.services.providers.provider_credentials_service import is_usable, resolved_config

_OPENAI_BASE_URL: Final = "https://api.openai.com/v1"
_RETRYABLE: Final = frozenset({429, 500, 502, 503, 504})
_ERROR_BODY_CHARS: Final = 300


class HostedEmbeddingError(RuntimeError):
    """OpenAI refused or failed an embedding request."""


class _Embedding(BaseModel):
    index: int
    embedding: list[float]


class _EmbeddingsResponse(BaseModel):
    data: list[_Embedding]


_clients: dict[asyncio.AbstractEventLoop, httpx.AsyncClient] = {}


def _api_key() -> str | None:
    """Return the key to embed with: the scripted stub's under sim, else a usable OpenAI key."""
    if settings.GAIA_SIM_MODE:
        return SIM_STUB_API_KEY
    config = resolved_config(CredentialProviderName.OPENAI)
    if config is None or not is_usable(CredentialProviderName.OPENAI, config):
        return None
    return config.api_key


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
        client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=HOSTED_EMBEDDING_TIMEOUT_SECONDS,
        )
        _clients[loop] = client
    return client


_Tokens: TypeAlias = list[int]


def _fit(text: str) -> _Tokens:
    """Tokenize a text and cut it to the model's input limit; OpenAI embeds token arrays as sent."""
    tokens = tiktoken.encoding_for_model(MEMORY_VECTOR_MODEL).encode_ordinary(text)
    return tokens[:HOSTED_EMBEDDING_MAX_INPUT_TOKENS]


def _batches(texts: Sequence[str]) -> list[list[_Tokens]]:
    """Group fitted inputs in order, each batch under both the input and token caps of one request."""
    batches: list[list[_Tokens]] = []
    batch: list[_Tokens] = []
    batch_tokens = 0
    for tokens in map(_fit, texts):
        if batch and (
            len(batch) == HOSTED_EMBEDDING_BATCH_TEXTS
            or batch_tokens + len(tokens) > HOSTED_EMBEDDING_MAX_REQUEST_TOKENS
        ):
            batches.append(batch)
            batch, batch_tokens = [], 0
        batch.append(tokens)
        batch_tokens += len(tokens)
    if batch:
        batches.append(batch)
    return batches


async def _post(inputs: list[_Tokens]) -> httpx.Response:
    return await _client().post(
        f"{_base_url().rstrip('/')}/embeddings",
        json={
            "model": MEMORY_VECTOR_MODEL,
            "input": inputs,
            "dimensions": HOSTED_EMBEDDING_MODEL.dims,
        },
    )


def _vectors(response: httpx.Response, inputs: list[_Tokens]) -> list[list[float]]:
    if response.is_error:
        raise HostedEmbeddingError(
            f"{MEMORY_VECTOR_MODEL}: HTTP {response.status_code} {response.text[:_ERROR_BODY_CHARS]}"
        )
    data = _EmbeddingsResponse.model_validate_json(response.content).data
    if len(data) != len(inputs):
        raise HostedEmbeddingError(
            f"{MEMORY_VECTOR_MODEL}: {len(data)} vectors for {len(inputs)} texts"
        )
    return [item.embedding for item in sorted(data, key=lambda item: item.index)]


async def _embed(inputs: list[_Tokens], *, retries: int) -> list[list[float]]:
    """Retry transport errors and retryable statuses with backoff; the last try stands."""
    for attempt in range(retries):
        try:
            response = await _post(inputs)
        except httpx.TransportError:
            await asyncio.sleep(2**attempt)
            continue
        if response.status_code not in _RETRYABLE:
            return _vectors(response, inputs)
        await asyncio.sleep(2**attempt)
    return _vectors(await _post(inputs), inputs)


async def embed_documents(texts: Sequence[str]) -> list[list[float]]:
    """Embed memory contents for storage, retried, in the input's order."""
    # A canvas can run to megabytes; tokenizing it on the loop would stall every other request.
    batches = await asyncio.to_thread(_batches, texts)
    results = await asyncio.gather(
        *(_embed(batch, retries=HOSTED_EMBEDDING_RETRIES) for batch in batches)
    )
    return [vector for result in results for vector in result]


async def embed_query(text: str) -> list[float]:
    """Embed one query on the reply path: no retry, the caller's budget bounds it."""
    (vector,) = await _embed([await asyncio.to_thread(_fit, text)], retries=0)
    return vector
