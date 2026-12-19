"""init_embeddings picks the stub under sim, Gemini when a Google key exists, and the keyless local model otherwise."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from google.genai.errors import APIError, ClientError, ServerError
from google.genai.types import EmbedContentConfig
from langchain_google_genai import GoogleGenerativeAIEmbeddings
import pytest

from app.agents.tools.core import store as store_module
from app.agents.tools.core.hosted_embeddings import HostedEmbeddings
from app.agents.tools.core.local_embeddings import FastEmbedEmbeddings
from app.agents.tools.core.store import init_embeddings
from app.config.settings import settings
from app.constants.catalog import GEMINI_EMBEDDING_MODEL
from app.constants.log_tags import LogTag
from app.embeddings import hosted
from shared.py.retry import RetryPolicy
from tests.helpers import captured_wide_event

_VECTOR = [0.25, 0.5]
_NO_WAIT_RETRY = RetryPolicy(retries=3, min_s=0.0, max_s=0.0)


def test_a_google_key_selects_gemini_embeddings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "google-test-key")  # pragma: allowlist secret
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)

    embeddings = init_embeddings().loader_func()

    assert isinstance(embeddings, GoogleGenerativeAIEmbeddings)
    assert embeddings.model == GEMINI_EMBEDDING_MODEL


def test_no_google_key_falls_back_to_the_local_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)

    embeddings = init_embeddings().loader_func()

    assert isinstance(embeddings, FastEmbedEmbeddings)


@pytest.mark.regression
@pytest.mark.parametrize("google_key", [None, "google-test-key"])
def test_sim_mode_embeds_the_catalog_on_the_hosted_client(
    monkeypatch: pytest.MonkeyPatch, google_key: str | None
) -> None:
    """Regression: the sim stack embedded the catalog on the local CPU model, ~4 min of every boot."""
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", True)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", google_key)

    embeddings = init_embeddings().loader_func()

    assert isinstance(embeddings, HostedEmbeddings)


async def test_hosted_catalog_embeddings_go_through_the_hosted_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documents = AsyncMock(return_value=[[1.0], [2.0]])
    query = AsyncMock(return_value=[3.0])
    monkeypatch.setattr(hosted, "embed_documents", documents)
    monkeypatch.setattr(hosted, "embed_query", query)

    embeddings = HostedEmbeddings()

    assert await embeddings.aembed_documents(["a", "b"]) == [[1.0], [2.0]]
    assert await embeddings.aembed_query("find mail") == [3.0]
    documents.assert_awaited_once_with(["a", "b"])
    query.assert_awaited_once_with("find mail")


def _rate_limited() -> ClientError:
    return ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}})


def _gemini(
    monkeypatch: pytest.MonkeyPatch, *answers: object
) -> tuple[GoogleGenerativeAIEmbeddings, AsyncMock]:
    """Build the configured Gemini embeddings, its SDK call answering each of answers in turn."""
    monkeypatch.setattr(store_module, "_EMBED_QUERY_RETRY", _NO_WAIT_RETRY, raising=False)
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
    assert [(w["msg"], w["attempt"]) for w in event["warnings"]] == [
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
