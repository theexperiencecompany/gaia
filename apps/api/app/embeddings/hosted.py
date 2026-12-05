"""Embeddings from OpenAI's hosted model — no CPU of ours.

text-embedding-3-small was chosen on 2026-11-15 by the retrieval A/B
(scripts/memory_benchmark/embedding_ab.py): best of the hosted candidates on the
GAIA probes, significantly ahead of the local stack on LongMemEval, and 193ms
p50 / 306ms p95 for one query from the prod host.
"""

import asyncio
from collections.abc import Sequence
from functools import cache
from typing import Final

import httpx
from pydantic import BaseModel
import tiktoken

from app.constants.memory import (
    HOSTED_EMBEDDING_BATCH_TEXTS,
    HOSTED_EMBEDDING_MAX_INPUT_TOKENS,
    HOSTED_EMBEDDING_MAX_REQUEST_TOKENS,
    HOSTED_EMBEDDING_RETRIES,
    HOSTED_EMBEDDING_TIMEOUT_SECONDS,
    MEMORY_VECTOR_MODEL,
)
from app.constants.providers import CredentialProviderName
from app.services.providers.provider_credentials_service import is_usable, resolved_config

_EMBEDDINGS_URL: Final = "https://api.openai.com/v1/embeddings"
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


def configured() -> bool:
    """Whether an OpenAI key is available to embed with."""
    config = resolved_config(CredentialProviderName.OPENAI)
    return config is not None and is_usable(CredentialProviderName.OPENAI, config)


def _client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or client.is_closed:
        config = resolved_config(CredentialProviderName.OPENAI)
        if config is None or not is_usable(CredentialProviderName.OPENAI, config):
            raise HostedEmbeddingError("OpenAI is not configured")
        client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {config.api_key}"},
            timeout=HOSTED_EMBEDDING_TIMEOUT_SECONDS,
        )
        _clients[loop] = client
    return client


@cache
def _encoding() -> tiktoken.Encoding:
    return tiktoken.encoding_for_model(MEMORY_VECTOR_MODEL)


def _fit(text: str) -> tuple[str, int]:
    """Cut a text to the model's input limit, returning it with its token count."""
    tokens = _encoding().encode(text, disallowed_special=())
    if len(tokens) <= HOSTED_EMBEDDING_MAX_INPUT_TOKENS:
        return text, len(tokens)
    return _encoding().decode(
        tokens[:HOSTED_EMBEDDING_MAX_INPUT_TOKENS]
    ), HOSTED_EMBEDDING_MAX_INPUT_TOKENS


def _batches(texts: Sequence[str]) -> list[list[str]]:
    """Group fitted texts in order, each batch under both the text and token caps of one request."""
    batches: list[list[str]] = []
    batch: list[str] = []
    batch_tokens = 0
    for text, tokens in map(_fit, texts):
        if batch and (
            len(batch) == HOSTED_EMBEDDING_BATCH_TEXTS
            or batch_tokens + tokens > HOSTED_EMBEDDING_MAX_REQUEST_TOKENS
        ):
            batches.append(batch)
            batch, batch_tokens = [], 0
        batch.append(text)
        batch_tokens += tokens
    if batch:
        batches.append(batch)
    return batches


async def _post(texts: list[str]) -> httpx.Response:
    return await _client().post(
        _EMBEDDINGS_URL, json={"model": MEMORY_VECTOR_MODEL, "input": texts}
    )


def _vectors(response: httpx.Response, texts: list[str]) -> list[list[float]]:
    if response.is_error:
        raise HostedEmbeddingError(
            f"{MEMORY_VECTOR_MODEL}: HTTP {response.status_code} {response.text[:_ERROR_BODY_CHARS]}"
        )
    data = _EmbeddingsResponse.model_validate_json(response.content).data
    if len(data) != len(texts):
        raise HostedEmbeddingError(
            f"{MEMORY_VECTOR_MODEL}: {len(data)} vectors for {len(texts)} texts"
        )
    return [item.embedding for item in sorted(data, key=lambda item: item.index)]


async def _embed(texts: list[str], *, retries: int) -> list[list[float]]:
    """Retry transport errors and retryable statuses with backoff; the last try stands."""
    for attempt in range(retries):
        try:
            response = await _post(texts)
        except httpx.TransportError:
            await asyncio.sleep(2**attempt)
            continue
        if response.status_code not in _RETRYABLE:
            return _vectors(response, texts)
        await asyncio.sleep(2**attempt)
    return _vectors(await _post(texts), texts)


async def embed_documents(texts: Sequence[str]) -> list[list[float]]:
    """Embed memory contents for storage, retried, in the input's order."""
    results = await asyncio.gather(
        *(_embed(batch, retries=HOSTED_EMBEDDING_RETRIES) for batch in _batches(texts))
    )
    return [vector for result in results for vector in result]


async def embed_query(text: str) -> list[float]:
    """Embed one query on the reply path: no retry, the caller's budget bounds it."""
    (vector,) = await _embed([_fit(text)[0]], retries=0)
    return vector
