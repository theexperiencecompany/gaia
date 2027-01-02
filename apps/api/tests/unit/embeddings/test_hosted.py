"""The OpenAI embedding client: order across batches, retries, and loud failures."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.config.settings import settings
from app.constants import memory as memory_constants
from app.constants.llm import SIM_STUB_API_KEY
from app.constants.llm_ledger import LlmJob, LlmStep
from app.constants.memory import (
    HOSTED_EMBEDDING_MODEL,
    HOSTED_EMBEDDING_RETRIES,
    MEMORY_VECTOR_MODEL,
)
from app.embeddings import hosted
from app.services.providers.provider_credentials_service import ProviderConfig
from tests.model_wire import LedgerRecorder


class _WordEncoding:
    """One token per word, valued at the word's length, so tests stay offline and readable."""

    def encode_ordinary(self, text: str) -> list[int]:
        return [len(word) for word in text.split()]


def _word_encoding(model: str) -> _WordEncoding:
    assert model == MEMORY_VECTOR_MODEL
    return _WordEncoding()


@pytest.fixture(autouse=True)
def _offline_tokenizer() -> Iterator[None]:
    with patch("tiktoken.encoding_for_model", _word_encoding):
        yield


def _client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler)


def _reply(vectors: list[list[float]], *, reverse: bool = False) -> httpx.Response:
    data = [{"index": i, "embedding": v} for i, v in enumerate(vectors)]
    return httpx.Response(200, json={"data": list(reversed(data)) if reverse else data})


async def test_documents_come_back_in_input_order_across_batches() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        # OpenAI does not promise data in input order; the index field is the contract.
        return _reply([[float(len(t))] for t in texts], reverse=True)

    texts = ["x" * n for n in (9, 3, 8, 4, 7)]
    with (
        patch.object(hosted, "_client", return_value=_client(httpx.MockTransport(respond))),
        patch.object(hosted, "HOSTED_EMBEDDING_BATCH_TEXTS", 2),
    ):
        vectors = await hosted.embed_documents(texts)

    assert vectors == [[9.0], [3.0], [8.0], [4.0], [7.0]]


async def test_a_refused_request_raises_with_the_providers_reason() -> None:
    refused = httpx.MockTransport(
        lambda _r: httpx.Response(400, json={"error": {"message": "bad input"}})
    )
    with (
        patch.object(hosted, "_client", return_value=_client(refused)),
        pytest.raises(hosted.HostedEmbeddingError, match="bad input"),
    ):
        await hosted.embed_query("hi")


async def test_fewer_vectors_than_texts_raises_instead_of_shrinking() -> None:
    short = httpx.MockTransport(lambda _r: _reply([[1.0]]))
    with (
        patch.object(hosted, "_client", return_value=_client(short)),
        pytest.raises(hosted.HostedEmbeddingError, match="1 vectors for 2 texts"),
    ):
        await hosted.embed_documents(["a", "b"])


def _scripted(*outcomes: httpx.Response | Exception) -> tuple[httpx.AsyncClient, list[object]]:
    """Answer each request with the next outcome, recording each request's body."""
    remaining = list(outcomes)
    bodies: list[object] = []

    def respond(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        outcome = remaining.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return _client(httpx.MockTransport(respond)), bodies


async def test_documents_retry_a_retryable_status_with_exponential_backoff() -> None:
    client, bodies = _scripted(httpx.Response(503), httpx.Response(429), _reply([[1.0], [2.0]]))
    with (
        patch.object(hosted, "_client", return_value=client),
        patch.object(asyncio, "sleep", AsyncMock()) as sleep,
    ):
        vectors = await hosted.embed_documents(["a", "b"])

    assert vectors == [[1.0], [2.0]]
    assert [call.args[0] for call in sleep.await_args_list] == [1, 2]
    assert (
        bodies
        == [
            {
                "model": MEMORY_VECTOR_MODEL,
                "input": ["a", "b"],
                "dimensions": HOSTED_EMBEDDING_MODEL.dims,
            }
        ]
        * 3
    )


async def test_documents_retry_a_dropped_connection_then_raise_the_last_one() -> None:
    client, bodies = _scripted(*(httpx.ConnectError(f"down {n}") for n in range(3)))
    with (
        patch.object(hosted, "_client", return_value=client),
        patch.object(asyncio, "sleep", AsyncMock()) as sleep,
        pytest.raises(httpx.ConnectError, match="down 2"),
    ):
        await hosted.embed_documents(["a"])

    assert len(bodies) == HOSTED_EMBEDDING_RETRIES + 1
    assert [call.args[0] for call in sleep.await_args_list] == [1, 2]


async def test_a_status_still_retryable_on_the_last_try_raises_it() -> None:
    client, bodies = _scripted(*(httpx.Response(502) for _ in range(3)))
    with (
        patch.object(hosted, "_client", return_value=client),
        patch.object(asyncio, "sleep", AsyncMock()),
        pytest.raises(hosted.HostedEmbeddingError, match="HTTP 502"),
    ):
        await hosted.embed_documents(["a"])

    assert len(bodies) == HOSTED_EMBEDDING_RETRIES + 1


async def test_a_query_is_sent_alone_and_never_retried() -> None:
    """The reply path's budget bounds a query; a backoff sleep would only burn it."""
    client, bodies = _scripted(httpx.Response(503), _reply([[1.0]]))
    with (
        patch.object(hosted, "_client", return_value=client),
        patch.object(asyncio, "sleep", AsyncMock()) as sleep,
        pytest.raises(hosted.HostedEmbeddingError, match="HTTP 503"),
    ):
        await hosted.embed_query("hi")

    assert bodies == [
        {"model": MEMORY_VECTOR_MODEL, "input": ["hi"], "dimensions": HOSTED_EMBEDDING_MODEL.dims}
    ]
    sleep.assert_not_awaited()


def _sent_to(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Record every request the real client builds, with its real headers, instead of sending it."""
    sent: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _reply([[1.0]])

    transport = httpx.MockTransport(respond)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *, headers, timeout, **_: real_client(
            transport=transport, headers=headers, timeout=timeout
        ),
    )
    monkeypatch.setattr(hosted, "_clients", {})
    return sent


async def test_outside_sim_the_embeddings_go_to_openai_on_its_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-real")  # pragma: allowlist secret
    sent = _sent_to(monkeypatch)

    await hosted.embed_query("hi")

    assert [str(r.url) for r in sent] == ["https://api.openai.com/v1/embeddings"]
    assert (b"Authorization", b"Bearer sk-real") in sent[0].headers.raw


def test_a_stored_openai_credential_without_a_key_is_not_embedded_with(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setattr(hosted, "resolved_config", lambda _provider: ProviderConfig(api_key=""))

    assert not hosted.configured()


@pytest.mark.regression
@pytest.mark.parametrize("openai_key", [None, "sk-real"])
async def test_sim_mode_embeds_on_the_stub_whatever_openai_key_the_launcher_left(
    monkeypatch: pytest.MonkeyPatch, openai_key: str | None
) -> None:
    """Regression: a sim launcher without the stub's embeddings env embedded nothing, or on real OpenAI."""
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", True)
    monkeypatch.setattr(settings, "OPENROUTER_BASE_URL", "http://stub.local/api/vX/")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", openai_key)
    sent = _sent_to(monkeypatch)

    await hosted.embed_query("hi")

    assert hosted.configured()
    assert [str(r.url) for r in sent] == ["http://stub.local/api/vX/embeddings"]
    assert (b"Authorization", f"Bearer {SIM_STUB_API_KEY}".encode()) in sent[0].headers.raw


async def test_a_refusal_quotes_a_bounded_slice_of_the_providers_body() -> None:
    client, _ = _scripted(httpx.Response(400, text="x" * 1000))
    with (
        patch.object(hosted, "_client", return_value=client),
        pytest.raises(hosted.HostedEmbeddingError) as raised,
    ):
        await hosted.embed_query("hi")

    assert str(raised.value).endswith(" " + "x" * 300)


def _recorded() -> tuple[httpx.AsyncClient, list[list[str | list[int]]]]:
    sent: list[list[str | list[int]]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["input"]
        sent.append(inputs)
        return _reply([[1.0] for _ in inputs])

    return _client(httpx.MockTransport(respond)), sent


@pytest.mark.regression
async def test_an_input_past_the_models_token_limit_is_cut_to_it() -> None:
    """Regression: a long document reached OpenAI whole and the 400 failed the prod release step."""
    client, sent = _recorded()
    limit = memory_constants.HOSTED_EMBEDDING_MAX_INPUT_TOKENS
    with patch.object(hosted, "_client", return_value=client):
        await hosted.embed_documents(["word " * (limit + 500), "short"])
        await hosted.embed_query("word " * (limit + 500))

    # One request takes strings or token arrays, never both, so the short text goes in its own.
    assert sent == [[[4] * limit], ["short"], [[4] * limit]]


async def test_a_text_that_must_fit_is_sent_as_text_without_loading_the_tokenizer() -> None:
    """The vocabulary holds ~45 MB for the life of the process; a token is at least one byte."""
    client, sent = _recorded()
    fits = "é" * (memory_constants.HOSTED_EMBEDDING_MAX_INPUT_TOKENS // 2)
    with (
        patch.object(hosted, "_client", return_value=client),
        patch("tiktoken.encoding_for_model") as load,
    ):
        await hosted.embed_query(fits)
        load.assert_not_called()

        load.return_value.encode_ordinary.return_value = [7]
        await hosted.embed_query(fits + "é")

    assert sent == [[fits], [[7]]]


async def test_a_text_of_exactly_the_limit_in_bytes_is_sent_as_text() -> None:
    client, sent = _recorded()
    text = "x" * memory_constants.HOSTED_EMBEDDING_MAX_INPUT_TOKENS
    with patch.object(hosted, "_client", return_value=client):
        await hosted.embed_query(text)

    assert sent == [[text]]


@pytest.mark.regression
async def test_batches_fill_the_request_token_budget_exactly_then_start_fresh() -> None:
    client, sent = _recorded()
    with (
        patch.object(hosted, "_client", return_value=client),
        patch.object(hosted, "HOSTED_EMBEDDING_MAX_REQUEST_TOKENS", 24),
    ):
        # Six bytes each, counted as bytes: the most tokens they could be.
        await hosted.embed_documents(["héllo"] * 9)

    assert [len(batch) for batch in sent] == [4, 4, 1]


@pytest.mark.parametrize(
    ("embed", "job"),
    [
        (lambda: hosted.embed_documents(["the user lives in Pune"]), LlmJob.INDEXING),
        (lambda: hosted.embed_query("where do I live"), LlmJob.SEARCH),
    ],
    ids=["documents", "query"],
)
async def test_an_embedding_writes_its_row_and_charges_nobody(
    llm_ledger: LedgerRecorder,
    embed: Callable[[], Awaitable[object]],
    job: LlmJob,
) -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [{"index": 0, "embedding": [1.0]}],
                "usage": {"prompt_tokens": 5_000, "total_tokens": 5_000},
            },
        )

    with patch.object(hosted, "_client", return_value=_client(httpx.MockTransport(respond))):
        await embed()

    row = await llm_ledger.row()
    assert (row.job, row.step, row.agent_name, row.model_requested) == (
        job,
        LlmStep.EMBEDDING,
        "embedding",
        MEMORY_VECTOR_MODEL,
    )
    # $0.02 per 1M tokens in, and an embedding has nothing out.
    assert (row.input_tokens, row.output_tokens, row.cached_tokens, row.reasoning_tokens) == (
        5_000,
        0,
        0,
        0,
    )
    assert (row.cost_usd, row.cost_source, row.charge_to_budget) == (0.0001, "table", False)


async def test_every_try_of_an_embedding_is_its_own_row_of_the_same_job(
    llm_ledger: LedgerRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    answers = iter([httpx.Response(503), _reply([[1.0]])])
    flaky = _client(httpx.MockTransport(lambda _request: next(answers)))

    with (
        patch.object(hosted, "_client", return_value=flaky),
        patch.object(hosted, "HOSTED_EMBEDDING_RETRIES", 1),
    ):
        await hosted.embed_documents(["a"])

    assert [row.job for row in await llm_ledger.rows()] == [LlmJob.INDEXING] * 2
