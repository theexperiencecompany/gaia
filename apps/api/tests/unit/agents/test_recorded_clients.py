"""Every chat client GAIA builds writes one ledger row per provider request, read off the real wire.

Each provider's own client runs against tests/model_wire.py, so what is asserted is what its
usage block, price and finish reason become after LangChain has had its way with them.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable, Iterator
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.runnables.configurable import RunnableConfigurableFields
from pydantic import SecretStr
import pytest

from app.agents.llm import client as llm_client
from app.agents.llm.client import ainvoke_llm, init_openai_llm, metered_config, one_shot_client
from app.agents.llm.exceptions import LLMStreamStallError
from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.agents.llm.recorded import (
    ChatGoogleGenerativeAI,
    ChatOpenAI,
    ChatOpenRouter,
    RecordedChatModel,
    SyncModelCallError,
)
from app.agents.llm.wire import ModelRunnable
from app.agents.llm.workers_ai import ChatWorkersAI
from app.config.settings import settings
from app.constants.llm import CLOUDFLARE_MODEL_NAME, DEFAULT_MODEL_NAME, LLMProviderName, ModelUse
from app.db.repositories.llm_calls import llm_calls_repository
from app.models.llm_call_models import LLMCallDocument
import app.patches  # noqa: F401 -- the patched usage readers are what production runs
from app.services.providers.provider_credentials_service import ProviderConfig
from tests.model_wire import USAGE, ModelWire

USER = "6a40d2f0c1b2a3d4e5f60718"
KEY = SecretStr("sk-test")


@pytest.fixture
def wire() -> Iterator[ModelWire]:
    with ModelWire() as server:
        yield server


@pytest.fixture
def ledger() -> Iterator[AsyncMock]:
    async def stored(doc: LLMCallDocument) -> LLMCallDocument:
        return doc

    with patch.object(llm_calls_repository, "create", AsyncMock(side_effect=stored)) as create:
        yield create


async def _rows(ledger: AsyncMock) -> list[LLMCallDocument]:
    """Let the spawned inserts finish and return every row written."""
    pending = [t for t in asyncio.all_tasks() if t.get_name().startswith("llm_calls_ledger")]
    if pending:
        await asyncio.wait(pending, timeout=5)
    return [call.args[0] for call in ledger.await_args_list]


def _openai_direct(wire: ModelWire, streaming: bool) -> BaseChatModel:
    return ChatOpenAIDirect(
        model="gpt-6-luna", api_key=KEY, base_url=wire.base_url, streaming=streaming, max_retries=0
    )


def _openai_chat(wire: ModelWire, streaming: bool) -> BaseChatModel:
    return ChatOpenAI(
        model="gpt-6-luna",
        api_key=KEY,
        base_url=wire.base_url,
        streaming=streaming,
        stream_usage=True,
        max_retries=0,
    )


def _workers_ai(wire: ModelWire, streaming: bool) -> BaseChatModel:
    return ChatWorkersAI(
        model=CLOUDFLARE_MODEL_NAME,
        api_key=KEY,
        base_url=wire.base_url,
        streaming=streaming,
        stream_usage=True,
        max_retries=0,
    )


def _openrouter(wire: ModelWire, streaming: bool) -> BaseChatModel:
    return ChatOpenRouter(
        model=DEFAULT_MODEL_NAME,
        api_key=KEY,
        base_url=wire.base_url,
        streaming=streaming,
        stream_usage=True,
    )


def _gemini(wire: ModelWire, streaming: bool) -> BaseChatModel:
    return ChatGoogleGenerativeAI(
        model="gemini-3.1-flash-lite",
        google_api_key=KEY,
        base_url=wire.base_url.removesuffix("/api/v1"),
        streaming=streaming,
    )


def _per_million(plain: float, cached: float, written: float, output: float) -> float:
    """Return what USAGE costs at these prices per 1M tokens; plain input is what no cache touched."""
    plain_tokens = USAGE.input_tokens - USAGE.cached_tokens
    if written:
        plain_tokens -= USAGE.cache_write_tokens
    return (
        plain_tokens * plain
        + USAGE.cached_tokens * cached
        + (USAGE.cache_write_tokens * written)
        + USAGE.output_tokens * output
    ) / 1_000_000


#: Each client, the model its row asks for, what it writes to the cache as the row sees it, and its price.
_CLIENTS = [
    pytest.param(
        (
            _openai_direct,
            "gpt-6-luna",
            USAGE.cache_write_tokens,
            "table",
            _per_million(0.10, 0.01, 0.125, 0.50),
        ),
        id="openai-responses",
    ),
    pytest.param(
        (
            _openai_chat,
            "gpt-6-luna",
            USAGE.cache_write_tokens,
            "table",
            _per_million(0.10, 0.01, 0.125, 0.50),
        ),
        id="openai-chat",
    ),
    pytest.param(
        (
            _workers_ai,
            CLOUDFLARE_MODEL_NAME,
            USAGE.cache_write_tokens,
            "table",
            _per_million(0.30, 0.006, 0.0, 1.20),
        ),
        id="workers-ai",
    ),
    pytest.param(
        (_openrouter, DEFAULT_MODEL_NAME, USAGE.cache_write_tokens, "provider", USAGE.cost),
        id="openrouter",
    ),
    pytest.param(
        (_gemini, "gemini-3.1-flash-lite", 0, "table", _per_million(0.25, 0.025, 0.0, 1.50)),
        id="gemini",
        # google-genai subclasses aiohttp's session, which aiohttp discourages.
        marks=pytest.mark.filterwarnings("ignore:Inheritance class:DeprecationWarning"),
    ),
]


@pytest.mark.parametrize("streaming", [True, False], ids=["streamed", "whole"])
@pytest.mark.parametrize("client", _CLIENTS)
async def test_one_answer_is_one_row_at_the_providers_own_counts(
    wire: ModelWire,
    ledger: AsyncMock,
    client: tuple[Callable[[ModelWire, bool], BaseChatModel], str, int, str, float],
    streaming: bool,
) -> None:
    build, model, written, source, cost = client
    wire.states_price = source == "provider"

    await ainvoke_llm(build(wire, streaming), "hi", config=metered_config(USER), label="chatbot")

    [row] = await _rows(ledger)
    assert (row.model_requested, row.user_id, row.status) == (model, USER, "ok")
    assert (row.input_tokens, row.cached_tokens, row.output_tokens, row.reasoning_tokens) == (
        USAGE.input_tokens,
        USAGE.cached_tokens,
        USAGE.output_tokens,
        USAGE.reasoning_tokens,
    )
    assert row.cache_write_tokens == written
    assert row.cost_source == source
    assert row.cost_usd == pytest.approx(cost)
    assert row.finish_reason is not None
    assert row.duration_ms is not None


async def test_a_bare_call_on_a_client_is_recorded_however_it_is_wrapped(
    wire: ModelWire, ledger: AsyncMock
) -> None:
    """bind, with_config, abatch and astream each reach the provider their own way."""
    client = _openai_direct(wire, True)

    async def every_way(_state: object) -> None:
        await client.ainvoke("hi")
        await client.bind(prompt_cache_key="k").with_config(tags=["t"]).ainvoke("hi")
        await client.abatch(["one", "two"])
        async for _chunk in client.astream("hi"):
            pass

    await RunnableLambda(every_way).ainvoke(None, metered_config(USER))

    rows = await _rows(ledger)
    assert len(rows) == len(wire.requests) == 5
    assert {row.user_id for row in rows} == {USER}


@pytest.mark.regression
async def test_a_client_rebuilt_for_a_runs_own_model_still_records(
    wire: ModelWire, ledger: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LangChain rebuilds a configurable client from its fields on every call that picks a model."""
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setenv("OPENAI_BASE_URL", wire.base_url)
    monkeypatch.setattr(
        llm_client,
        "_require_provider_config",
        lambda _provider: ProviderConfig(api_key="sk-test", base_url=None, model=None),
    )
    configurable = cast(ModelRunnable, init_openai_llm().loader_func())
    config: RunnableConfig = {"configurable": {"model": "gpt-5.6-luna", "user_id": USER}}

    await ainvoke_llm(configurable, "hi", config=config, label="chatbot")

    [row] = await _rows(ledger)
    assert row.model_requested == "gpt-5.6-luna"


# --- requests that never answer ------------------------------------------------ #


async def test_every_refused_request_is_its_own_error_row(
    wire: ModelWire, ledger: AsyncMock
) -> None:
    """A retry is another request: an outage must read as every call the provider dropped."""
    wire.refuse_with = 400

    with pytest.raises(Exception, match="refused"):
        await ainvoke_llm(
            _openai_chat(wire, True), "hi", config=metered_config(USER), label="chatbot"
        )

    rows = await _rows(ledger)
    assert len(rows) == len(wire.requests) == 1
    assert (rows[0].status, rows[0].error_family) == ("error", "invalid_request")
    assert (rows[0].cost_usd, rows[0].input_tokens, rows[0].user_id) == (0.0, 0, USER)


@pytest.mark.parametrize("streaming", [True, False], ids=["streamed", "whole"])
async def test_a_call_its_caller_gave_up_on_leaves_a_cancelled_row(
    wire: ModelWire, ledger: AsyncMock, streaming: bool
) -> None:
    """A deadline or a Stop ends our side only; without a row nothing shows the provider was paid."""
    wire.answering.clear()

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.5):
            await _openai_direct(wire, streaming).ainvoke("hi")

    [row] = await _rows(ledger)
    assert (row.status, row.error_family) == ("error", "cancelled")


async def test_a_stream_its_reader_leaves_after_the_usage_arrived_is_still_paid_for(
    wire: ModelWire, ledger: AsyncMock
) -> None:
    written = asyncio.Event()

    async def store(doc: LLMCallDocument) -> LLMCallDocument:
        written.set()
        return doc

    ledger.side_effect = store
    stream = cast("AsyncGenerator[AIMessageChunk]", _openai_direct(wire, True).astream("hi"))
    async for chunk in stream:
        if chunk.usage_metadata:
            break
    await stream.aclose()
    # LangChain leaves the client's own stream to the loop's finalizer, a few turns away.
    await asyncio.wait_for(written.wait(), timeout=5)

    [row] = await _rows(ledger)
    assert (row.status, row.input_tokens) == ("ok", USAGE.input_tokens)


@pytest.mark.parametrize("call", ["invoke", "stream"])
def test_a_sync_call_is_refused_before_it_costs_anything(wire: ModelWire, call: str) -> None:
    """There is no loop to write its row on, so it would be spend nobody sees."""
    client = _openai_direct(wire, False)

    with pytest.raises(SyncModelCallError):
        list([client.invoke("hi")] if call == "invoke" else client.stream("hi"))

    assert wire.requests == []


# --- every factory hands out a recorded client ---------------------------------- #


def _concrete(client: Any) -> BaseChatModel:
    while isinstance(client, RunnableConfigurableFields):
        client = client.default
    return client


@pytest.fixture
def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    config = ProviderConfig(
        api_key="sk-test", base_url="http://127.0.0.1:9/v1", model="m", account_id="acct"
    )
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", False)
    monkeypatch.setattr(llm_client, "_require_provider_config", lambda _provider: config)
    monkeypatch.setattr("app.agents.llm.dev_lane.resolved_config", lambda _provider: config)
    monkeypatch.setattr("app.agents.llm.dev_lane.is_usable", lambda _provider, _config: True)


@pytest.mark.usefixtures("_configured")
@pytest.mark.parametrize("provider", list(LLMProviderName))
def test_every_one_shot_client_is_recorded(provider: LLMProviderName) -> None:
    client = one_shot_client(
        provider, "some-model", use=ModelUse.HELPER, temperature=0.1, reasoning=None
    )

    assert isinstance(client, RecordedChatModel)


@pytest.mark.usefixtures("_configured")
@pytest.mark.parametrize(
    "factory",
    [
        "init_gemini_llm",
        "init_openrouter_llm",
        "init_ollama_llm",
        "init_custom_llm",
        "init_openai_llm",
        "init_cloudflare_llm",
    ],
)
def test_every_graph_client_is_recorded(factory: str) -> None:
    lazy = getattr(llm_client, factory)()

    assert isinstance(_concrete(lazy.loader_func()), RecordedChatModel)


def test_the_sim_client_is_recorded() -> None:
    assert isinstance(llm_client._sim_llm(), RecordedChatModel)


async def test_a_stalled_stream_is_the_callers_to_handle_and_the_ledgers_to_note(
    wire: ModelWire, ledger: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm_client, "LLM_FIRST_CHUNK_DEADLINE_SECONDS", 0.3)
    monkeypatch.setattr(llm_client, "LLM_RETRY_MAX_ATTEMPTS", 1)
    wire.answering.clear()

    with pytest.raises(LLMStreamStallError):
        await llm_client.with_llm_retry(_openai_direct(wire, True), max_attempts=1).ainvoke("hi")

    [row] = await _rows(ledger)
    assert row.error_family == "cancelled"
