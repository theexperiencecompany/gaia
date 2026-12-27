"""init_embeddings picks hosted OpenAI when enabled and configured (or under sim), Gemini with a Google key as fallback, and local fastembed otherwise."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from google.genai.errors import APIError, ClientError, ServerError
from google.genai.types import EmbedContentConfig
from langchain_core.embeddings import Embeddings
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from pydantic import SecretStr
import pytest

from app.agents.tools.core import store as store_module
from app.agents.tools.core.hosted_embeddings import HostedEmbeddings
from app.agents.tools.core.local_embeddings import FastEmbedEmbeddings
from app.agents.tools.core.store import (
    RetryingGeminiEmbeddings,
    init_embeddings,
    start_catalog_query_embedding,
)
from app.config.settings import settings
from app.constants.catalog import CATALOG_EMBEDDINGS_PROVIDER, GEMINI_EMBEDDING_MODEL
from app.constants.llm_ledger import LlmJob, LlmStep
from app.constants.log_tags import LogTag
from app.core.lazy_loader import providers
from app.embeddings import hosted
from shared.py.retry import RetryPolicy
from tests.helpers import captured_wide_event
from tests.model_wire import LedgerRecorder

_VECTOR = [0.25, 0.5]
_NO_WAIT_RETRY = RetryPolicy(retries=3, min_s=0.0, max_s=0.0)


@pytest.fixture(autouse=True)
def _clear_catalog_query_cache() -> None:
    store_module._catalog_queries.clear()


def test_hosted_embeddings_win_over_gemini_when_enabled_and_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "google-test-key")  # pragma: allowlist secret
    monkeypatch.setattr(hosted, "configured", lambda: True)

    embeddings = init_embeddings().loader_func()

    assert isinstance(embeddings, HostedEmbeddings)


def test_selfhost_with_google_key_does_not_pick_hosted_embeddings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "google-test-key")  # pragma: allowlist secret
    monkeypatch.setattr(hosted, "configured", lambda: True)

    embeddings = init_embeddings().loader_func()

    assert isinstance(embeddings, RetryingGeminiEmbeddings)
    assert embeddings.model == GEMINI_EMBEDDING_MODEL


def test_a_google_key_selects_gemini_embeddings_when_hosted_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "google-test-key")  # pragma: allowlist secret
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setattr(hosted, "configured", lambda: False)

    embeddings = init_embeddings().loader_func()

    assert isinstance(embeddings, GoogleGenerativeAIEmbeddings)
    assert embeddings.model == GEMINI_EMBEDDING_MODEL


def test_no_hosted_or_google_key_falls_back_to_the_local_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setattr(hosted, "configured", lambda: False)

    embeddings = init_embeddings().loader_func()

    assert isinstance(embeddings, FastEmbedEmbeddings)


@pytest.mark.regression
@pytest.mark.parametrize("google_key", [None, "google-test-key"])
async def test_sim_mode_embeds_the_catalog_on_the_hosted_client(
    monkeypatch: pytest.MonkeyPatch, google_key: str | None
) -> None:
    """Regression: the sim stack embedded the catalog on the local CPU model, ~4 min of every boot."""
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", True)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", google_key)
    hosted_documents = AsyncMock(return_value=[_VECTOR])
    monkeypatch.setattr(hosted, "embed_documents", hosted_documents)
    for other in (FastEmbedEmbeddings, GoogleGenerativeAIEmbeddings):
        monkeypatch.setattr(other, "aembed_documents", AsyncMock(return_value=[[0.0]]))

    embeddings = init_embeddings().loader_func()
    assert isinstance(embeddings, Embeddings)
    vectors = await embeddings.aembed_documents(["a"])

    hosted_documents.assert_awaited_once_with(["a"])
    assert vectors == [_VECTOR]


def _rate_limited() -> ClientError:
    return ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}})


def _gemini(
    monkeypatch: pytest.MonkeyPatch, *answers: object
) -> tuple[GoogleGenerativeAIEmbeddings, AsyncMock]:
    """Build the configured Gemini embeddings, its SDK call answering each of answers in turn."""
    monkeypatch.setattr(store_module, "_EMBED_QUERY_RETRY", _NO_WAIT_RETRY, raising=False)
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setattr(hosted, "configured", lambda: False)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "google-test-key")  # pragma: allowlist secret
    embeddings = init_embeddings().loader_func()
    assert isinstance(embeddings, GoogleGenerativeAIEmbeddings)
    embed_content = AsyncMock(
        side_effect=[
            answer
            if isinstance(answer, APIError)
            else SimpleNamespace(embeddings=[SimpleNamespace(values=answer)])
            for answer in answers
        ]
    )
    embeddings.client = MagicMock()
    embeddings.client.aio.models.embed_content = embed_content
    return embeddings, embed_content


@pytest.mark.regression
async def test_a_rate_limited_query_embed_is_retried_until_it_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression for #1171: one 429 failed every namespace search and tool discovery with them."""
    embeddings, embed_content = _gemini(monkeypatch, _rate_limited(), ServerError(503, {}), _VECTOR)

    async with captured_wide_event() as event:
        assert await embeddings.aembed_query("email my boss") == _VECTOR

    assert embed_content.await_count == 3
    retries = [w for w in event["warnings"] if "retrying" in w["msg"]]
    assert [(w["msg"], w["attempt"]) for w in retries] == [
        (f"{LogTag.VECTOR} Gemini query embed failed, retrying", 1),
        (f"{LogTag.VECTOR} Gemini query embed failed, retrying", 2),
    ]


async def test_a_refused_query_embed_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    embeddings, embed_content = _gemini(monkeypatch, ClientError(400, {}), _VECTOR)

    with pytest.raises(Exception, match="400"):
        await embeddings.aembed_query("email my boss")

    assert embed_content.await_count == 1


async def test_a_quota_that_stays_exhausted_fails_after_the_last_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = _NO_WAIT_RETRY.retries + 1
    embeddings, embed_content = _gemini(monkeypatch, *(_rate_limited() for _ in range(attempts)))

    with pytest.raises(Exception, match="429"):
        await embeddings.aembed_query("email my boss")

    assert embed_content.await_count == attempts


async def test_a_retried_query_embed_sends_the_text_and_options_it_was_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embeddings, embed_content = _gemini(monkeypatch, _rate_limited(), _VECTOR)

    await embeddings.aembed_query(
        "email my boss", task_type="retrieval_document", title="Inbox", output_dimensionality=2
    )

    sent = EmbedContentConfig(
        task_type="RETRIEVAL_DOCUMENT", title="Inbox", output_dimensionality=2
    )
    assert [call.kwargs for call in embed_content.await_args_list] == [
        {"model": GEMINI_EMBEDDING_MODEL, "contents": "email my boss", "config": sent}
    ] * 2


@pytest.mark.parametrize("text", ["email my boss about it", "ok"], ids=["words", "under-a-token"])
@pytest.mark.parametrize("indexing", [True, False], ids=["documents", "query"])
async def test_a_catalog_embedding_writes_its_row_on_our_own_count(
    monkeypatch: pytest.MonkeyPatch, llm_ledger: LedgerRecorder, indexing: bool, text: str
) -> None:
    """Gemini reports no usage for an embedding, so the row says the counts are an estimate."""
    documents, query = AsyncMock(return_value=[_VECTOR, _VECTOR]), AsyncMock(return_value=_VECTOR)
    monkeypatch.setattr(GoogleGenerativeAIEmbeddings, "aembed_documents", documents)
    monkeypatch.setattr(GoogleGenerativeAIEmbeddings, "aembed_query", query)
    embeddings = RetryingGeminiEmbeddings(
        model=GEMINI_EMBEDDING_MODEL, google_api_key=SecretStr("k")
    )

    if indexing:
        options = {
            "batch_size": 7,
            "task_type": "retrieval_document",
            "titles": ["a", "b"],
            "output_dimensionality": 2,
        }
        assert await embeddings.aembed_documents([text, text], **options) == [_VECTOR, _VECTOR]
        documents.assert_awaited_once_with([text, text], **options)
    else:
        assert await embeddings.aembed_query(text) == _VECTOR

    row = await llm_ledger.row()
    tokens = max(1, len(text) * (2 if indexing else 1) // 4)
    assert (row.input_tokens, row.output_tokens, row.cached_tokens, row.reasoning_tokens) == (
        tokens,
        0,
        0,
        0,
    )
    assert (row.cost_source, row.step, row.agent_name) == (
        "estimated",
        LlmStep.EMBEDDING,
        "embedding",
    )
    assert row.job is (LlmJob.INDEXING if indexing else LlmJob.SEARCH)


async def test_identical_catalog_queries_within_ttl_share_one_gemini_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embeddings, embed_content = _gemini(monkeypatch, _VECTOR)

    first = await embeddings.aembed_query("hello")
    second = await embeddings.aembed_query("hello")

    assert first == second == _VECTOR
    assert embed_content.await_count == 1


async def test_failed_catalog_query_is_evicted_so_the_next_call_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embeddings, embed_content = _gemini(monkeypatch, ClientError(400, {}), _VECTOR)

    with pytest.raises(Exception, match="400"):
        await embeddings.aembed_query("retry-me")
    assert await embeddings.aembed_query("retry-me") == _VECTOR
    assert embed_content.await_count == 2


async def test_start_catalog_query_embedding_warms_cache_and_guards_uninitialized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(providers, "is_initialized", lambda name: False)
    start_catalog_query_embedding("warm-me")
    assert store_module._catalog_queries == {}

    embeddings, embed_content = _gemini(monkeypatch, _VECTOR)
    monkeypatch.setattr(
        providers, "is_initialized", lambda name: name == CATALOG_EMBEDDINGS_PROVIDER
    )
    monkeypatch.setattr(providers, "get", lambda _name: embeddings)
    start_catalog_query_embedding("warm-me")
    assert await embeddings.aembed_query("warm-me") == _VECTOR
    assert embed_content.await_count == 1


def test_start_catalog_query_embedding_is_safe_without_running_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        providers, "is_initialized", lambda name: name == CATALOG_EMBEDDINGS_PROVIDER
    )
    start_catalog_query_embedding("no-loop")
    assert store_module._catalog_queries == {}


async def test_start_catalog_query_embedding_is_noop_when_hosted_embeddings_active(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hosted_embed_query = AsyncMock(return_value=_VECTOR)
    monkeypatch.setattr(hosted, "embed_query", hosted_embed_query)
    monkeypatch.setattr(
        providers, "is_initialized", lambda name: name == CATALOG_EMBEDDINGS_PROVIDER
    )
    monkeypatch.setattr(providers, "get", lambda _name: HostedEmbeddings())

    start_catalog_query_embedding("warm-hosted")

    assert store_module._catalog_queries == {}
    hosted_embed_query.assert_not_called()
