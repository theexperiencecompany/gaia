"""What a provider's test request tells the user, whatever shape its error body has, and the row it leaves."""

from collections.abc import Iterator
import json
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app.constants.llm import LLMProviderName
from app.constants.llm_ledger import LlmJob, LlmStep
from app.constants.providers import (
    LLM_MODEL_PROFILES,
    CredentialProviderName,
    ProviderTestFailure,
)
from app.services.providers import provider_probe_service
from app.services.providers.provider_credentials_service import ProviderConfig
from app.services.providers.provider_probe_service import _wire_error_reason, probe_provider
from tests.model_wire import LedgerRecorder

_CHAT = "https://api.openai.com/v1/chat/completions"
_KEY = ProviderConfig(api_key="plain-secret", base_url=None, model="gpt-6-luna")


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch) -> Iterator[respx.Route]:
    monkeypatch.setattr(provider_probe_service, "assert_provider_endpoint_safe", AsyncMock())
    with respx.mock:
        yield respx.post(_CHAT)


@pytest.mark.parametrize("message", [404, ["bad", "key"], {"text": "bad key"}, True])
def test_an_error_message_that_is_not_text_falls_back_to_the_status(message: object) -> None:
    """It used to crash on .replace, so the setup page showed a server error."""
    response = httpx.Response(400, json={"error": {"message": message}})

    assert _wire_error_reason(response, "sk-secret") == "HTTP 400"


def test_the_providers_own_words_are_kept_with_the_key_redacted() -> None:
    response = httpx.Response(401, json={"error": {"message": "Bad key sk-secret given"}})

    assert _wire_error_reason(response, "sk-secret") == "Bad key [redacted] given"


async def test_an_accepted_key_writes_the_row_of_the_reply_it_paid_for(
    chat: respx.Route, llm_ledger: LedgerRecorder
) -> None:
    usage = {"prompt_tokens": 2_000, "completion_tokens": 16}
    chat.mock(return_value=httpx.Response(200, json={"choices": [], "usage": usage}))

    probe = await probe_provider(CredentialProviderName.OPENAI, _KEY)

    assert (probe.ok, probe.detail) == (True, "Connected to OpenAI")
    request = chat.calls.last.request
    assert (b"Authorization", b"Bearer plain-secret") in request.headers.raw
    assert json.loads(request.content) == {
        "model": "gpt-6-luna",
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "max_completion_tokens": 16,
    }
    row = await llm_ledger.row()
    assert (row.job, row.step, row.agent_name, row.model_requested) == (
        LlmJob.APP_SETUP,
        LlmStep.ONE_SHOT,
        "provider_probe",
        "gpt-6-luna",
    )
    assert (row.input_tokens, row.output_tokens, row.cached_tokens, row.reasoning_tokens) == (
        2_000,
        16,
        0,
        0,
    )
    assert (row.cost_source, row.charge_to_budget) == ("table", False)


async def test_an_endpoint_of_the_users_own_is_the_one_tried(
    chat: respx.Route, llm_ledger: LedgerRecorder
) -> None:
    own = respx.post("https://gateway.example/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"usage": {"prompt_tokens": 9}})
    )
    config = ProviderConfig(
        api_key="plain-secret", base_url="https://gateway.example/v1/", model="m-1"
    )

    assert (await probe_provider(CredentialProviderName.CUSTOM, config)).ok

    assert (own.call_count, chat.call_count) == (1, 0)
    assert (await llm_ledger.row()).model_requested == "m-1"


async def test_a_key_saved_with_no_model_is_tried_on_the_one_its_chats_would_use(
    chat: respx.Route, llm_ledger: LedgerRecorder
) -> None:
    chat.mock(return_value=httpx.Response(200, json={"usage": {"prompt_tokens": 9}}))

    await probe_provider(
        CredentialProviderName.OPENAI, ProviderConfig(api_key="plain-secret", base_url=None)
    )

    expected = LLM_MODEL_PROFILES[LLMProviderName.OPENAI].chat
    assert json.loads(chat.calls.last.request.content)["model"] == expected
    assert (await llm_ledger.row()).model_requested == expected


@pytest.mark.parametrize("body", ['{"choices": []}', "OK"], ids=["no-usage", "not-json"])
async def test_an_endpoint_that_does_not_say_what_it_used_still_connects(
    chat: respx.Route, llm_ledger: LedgerRecorder, body: str
) -> None:
    chat.mock(return_value=httpx.Response(200, text=body))

    assert (await probe_provider(CredentialProviderName.OPENAI, _KEY)).ok

    assert (await llm_ledger.row()).error_family == "no_usage"


async def test_a_partial_usage_block_counts_what_it_states(
    chat: respx.Route, llm_ledger: LedgerRecorder
) -> None:
    chat.mock(return_value=httpx.Response(200, json={"usage": {"prompt_tokens": 9}}))

    await probe_provider(CredentialProviderName.OPENAI, _KEY)

    row = await llm_ledger.row()
    assert (row.input_tokens, row.output_tokens) == (9, 0)


@pytest.mark.parametrize(
    ("status", "family", "failure", "detail"),
    [
        (
            401,
            "invalid_request",
            ProviderTestFailure.AUTH_REJECTED,
            "OpenAI rejected the key: Bad key [redacted]",
        ),
        (
            503,
            "provider_unavailable",
            None,
            "OpenAI refused the test request: Bad key [redacted]",
        ),
    ],
)
async def test_a_refused_key_is_a_failed_call_and_not_a_lost_one(
    chat: respx.Route,
    llm_ledger: LedgerRecorder,
    status: int,
    family: str,
    failure: ProviderTestFailure | None,
    detail: str,
) -> None:
    """A mistyped key once logged an error saying its spend was unknown."""
    chat.mock(
        return_value=httpx.Response(status, json={"error": {"message": "Bad key plain-secret"}})
    )

    probe = await probe_provider(CredentialProviderName.OPENAI, _KEY)

    assert (probe.ok, probe.detail) == (False, detail)
    if failure is not None:
        assert probe.failure is failure
    assert (await llm_ledger.row()).error_family == family
