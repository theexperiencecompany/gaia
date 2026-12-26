"""Every chat client GAIA builds writes one ledger row per provider request, read off the real wire.

Each provider's own client runs against tests/model_wire.py, so what is asserted is what its
usage block, price and finish reason become after LangChain has had its way with them.
"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator
from typing import Any, cast, override
from unittest.mock import AsyncMock, patch

from langchain_core.callbacks import AsyncCallbackHandler, AsyncCallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    message_chunk_to_message,
)
from langchain_core.messages.ai import UsageMetadata, add_ai_message_chunks
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult, LLMResult
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.runnables.configurable import RunnableConfigurableFields
from pydantic import Field, SecretStr
import pytest

from app.agents.llm import client as llm_client
from app.agents.llm.client import (
    LLMInvokeOptions,
    ainvoke_llm,
    init_openai_llm,
    metered_config,
    one_shot_client,
)
from app.agents.llm.exceptions import LLMStallError
from app.agents.llm.openai_direct import ChatOpenAIDirect
from app.agents.llm.prompt_shape import PromptShape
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
from app.constants.llm import (
    CLOUDFLARE_MODEL_NAME,
    DEFAULT_MODEL_NAME,
    LLMProviderName,
    ModelUse,
    ReasoningLevel,
)
from app.constants.llm_ledger import LlmJob, LlmStep
import app.patches  # noqa: F401 -- the patched usage readers are what production runs
from app.services.providers.provider_credentials_service import ProviderConfig
from tests.helpers import last_await
from tests.model_wire import UPSTREAM, USAGE, LedgerRecorder, ModelWire, served

USER = "6a40d2f0c1b2a3d4e5f60718"
KEY = SecretStr("sk-test")


@pytest.fixture
def wire() -> Iterator[ModelWire]:
    with ModelWire() as server:
        yield server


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


#: The model each answer says served it, and the upstream where the API names one.
_SERVED_BY = {
    "gpt-6-luna": (served("gpt-6-luna"), None),
    CLOUDFLARE_MODEL_NAME: (served(CLOUDFLARE_MODEL_NAME), None),
    DEFAULT_MODEL_NAME: (served(DEFAULT_MODEL_NAME), UPSTREAM),
    "gemini-3.1-flash-lite": ("gemini-served", None),
}


@pytest.mark.parametrize("streaming", [True, False], ids=["streamed", "whole"])
@pytest.mark.parametrize("client", _CLIENTS)
async def test_one_answer_is_one_row_at_the_providers_own_counts(
    wire: ModelWire,
    llm_ledger: LedgerRecorder,
    client: tuple[Callable[[ModelWire, bool], BaseChatModel], str, int, str, float],
    streaming: bool,
) -> None:
    build, model, written, source, cost = client
    wire.states_price = source == "provider"

    await ainvoke_llm(build(wire, streaming), "hi", config=metered_config(USER), label="chatbot")

    row = await llm_ledger.row()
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
    assert (row.model_served, row.provider) == _SERVED_BY[model]


@pytest.mark.parametrize("streaming", [True, False], ids=["streamed", "whole"])
@pytest.mark.parametrize(
    ("build", "generation"),
    [(_openai_direct, "resp_1"), (_openrouter, "gen-1")],
    ids=["openai", "openrouter"],
)
async def test_the_row_keeps_the_id_its_provider_can_look_the_call_up_by(
    wire: ModelWire,
    llm_ledger: LedgerRecorder,
    build: Callable[[ModelWire, bool], BaseChatModel],
    generation: str,
    streaming: bool,
) -> None:
    await build(wire, streaming).ainvoke("hi")

    assert (await llm_ledger.row()).generation_id == generation


@pytest.mark.parametrize("arguments", ['{"path": "a.txt"}', "not json"], ids=["valid", "invalid"])
@pytest.mark.parametrize("streaming", [True, False], ids=["streamed", "whole"])
async def test_a_step_that_called_a_tool_is_a_tool_step(
    wire: ModelWire, llm_ledger: LedgerRecorder, streaming: bool, arguments: str
) -> None:
    """Even one whose arguments no tool can take: the model still chose to call it."""
    wire.calls_tool = ("read_file", arguments)

    await _agent_step(_openai_chat(wire, streaming))

    assert (await llm_ledger.row()).step is LlmStep.TOOL_STEP


async def test_a_step_that_answered_in_words_is_a_reply(
    wire: ModelWire, llm_ledger: LedgerRecorder
) -> None:
    await _agent_step(_openai_chat(wire, True))

    assert (await llm_ledger.row()).step is LlmStep.REPLY


async def _agent_step(client: ModelRunnable) -> None:
    config: RunnableConfig = {
        "configurable": {"user_id": USER, "thread_id": "executor_1", "job": LlmJob.CHAT}
    }
    await ainvoke_llm(
        client,
        [HumanMessage("hi", id="asked")],
        config=config,
        label="executor_agent",
        options=LLMInvokeOptions(meter_auxiliary=False),
    )


@pytest.mark.parametrize(
    ("bound", "cache_key"),
    [
        ({"prompt_cache_key": "conv-executor", "session_id": "s-1"}, "conv-executor"),
        ({"session_id": "s-1"}, "s-1"),
        ({}, None),
        ({"tool_placements": {"read_file": "asked"}}, None),
    ],
    ids=["openai", "openrouter", "none", "a-tool-loaded-mid-run"],
)
async def test_a_steps_prompt_is_measured_with_its_tools_model_and_cache_key(
    wire: ModelWire, llm_ledger: LedgerRecorder, bound: dict[str, Any], cache_key: str | None
) -> None:
    tools = [{"type": "function", "function": {"name": "read_file", "parameters": {}}}]
    explain = AsyncMock(return_value=None)
    scripted = _RecordedScript(chunks=[_words("ok", usage=(10, 1))])

    with patch("app.services.llm_metering.explain_cache_use", explain):
        await _agent_step(scripted.bind(tools=tools, **bound))
        await llm_ledger.rows()

    [shape] = last_await(explain).args
    assert shape == PromptShape.of(
        [HumanMessage("hi", id="asked")],
        tools,
        model="scripted-model",
        cache_key=cache_key,
        tool_placements=bound.get("tool_placements"),
    )


# --- what the recorder passes through -------------------------------------------- #


def _words(text: str, usage: tuple[int, int] | None = None) -> AIMessageChunk:
    counts = (
        None
        if usage is None
        else UsageMetadata(input_tokens=usage[0], output_tokens=usage[1], total_tokens=sum(usage))
    )
    return AIMessageChunk(content=text, usage_metadata=counts)


class _Script(BaseChatModel):
    """Answers with fixed chunks and notes what each request was handed."""

    chunks: list[AIMessageChunk]
    handed: list[dict[str, Any]] = Field(default_factory=list)

    @property
    @override
    def _llm_type(self) -> str:
        return "script"

    @override
    def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
        raise NotImplementedError

    @override
    async def _agenerate(
        self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> ChatResult:
        self.handed.append({"stop": stop, "run_manager": run_manager, **kwargs})
        message = cast(AIMessage, message_chunk_to_message(add_ai_message_chunks(*self.chunks)))
        return ChatResult(generations=[ChatGeneration(message=message)])

    @override
    async def _astream(
        self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.handed.append({"stop": stop, "run_manager": run_manager, **kwargs})
        for chunk in self.chunks:
            yield ChatGenerationChunk(message=chunk)


class _RecordedScript(RecordedChatModel, _Script):
    """The script, recorded."""

    model: str = "scripted-model"


@pytest.mark.usefixtures("llm_ledger")
async def test_a_request_reaches_the_client_as_it_was_made() -> None:
    client = _RecordedScript(chunks=[_words("ok", usage=(10, 1))])
    manager = cast(AsyncCallbackManagerForLLMRun, object())
    asked = {"stop": ["END"], "run_manager": manager, "seed": 7}

    await client._agenerate([HumanMessage("hi")], **asked)
    async for _chunk in client._astream([HumanMessage("hi")], **asked):
        pass

    assert client.handed == [asked, asked]


async def test_a_config_stop_and_parameters_given_to_the_call_all_arrive(
    llm_ledger: LedgerRecorder,
) -> None:
    client = _RecordedScript(chunks=[_words("ok", usage=(10, 1))])
    heard = _Heard()
    config: RunnableConfig = {"configurable": {"user_id": USER}, "callbacks": [heard]}

    await client.ainvoke("hi", config, stop=["END"], seed=7)
    async for _chunk in client.astream("hi", config, stop=["END"], seed=7):
        pass

    assert [(each["stop"], each["seed"]) for each in client.handed] == [(["END"], 7)] * 2
    assert heard.ended == 2
    # Nothing made this config ambient, and the row still says whose call it was.
    assert [row.user_id for row in await llm_ledger.rows()] == [USER, USER]


class _Heard(AsyncCallbackHandler):
    def __init__(self) -> None:
        self.ended = 0

    @override
    async def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        self.ended += 1


async def test_a_reader_is_not_booked_under_the_stream_it_reads(
    llm_ledger: LedgerRecorder,
) -> None:
    """Its own calls run between chunks, in the stream's context."""
    client = _RecordedScript(chunks=[_words("a", usage=(10, 1)), _words("b")])
    async for _chunk in client.astream("hi", {"configurable": {"user_id": USER}}):
        await _RecordedScript(chunks=[_words("ok", usage=(3, 1))]).ainvoke("mine")

    assert {row.input_tokens: row.user_id for row in await llm_ledger.rows()} == {
        10: USER,
        3: None,
    }


async def test_usage_told_in_parts_adds_up(llm_ledger: LedgerRecorder) -> None:
    """LangChain's own rule for a stream: each chunk's counts are what it adds."""
    client = _RecordedScript(
        chunks=[_words("a", usage=(100, 1)), _words("b", usage=(0, 5)), _words("c")]
    )

    async for _chunk in client.astream("hi"):
        pass

    row = await llm_ledger.row()
    assert (row.input_tokens, row.output_tokens) == (100, 6)


async def test_a_client_that_answers_by_streaming_from_itself_is_one_call(
    wire: ModelWire, llm_ledger: LedgerRecorder
) -> None:
    """ChatOpenRouter's _agenerate reads its own _astream when the client streams."""
    client = cast(ChatOpenRouter, _openrouter(wire, True))

    await client._agenerate([HumanMessage("hi")])
    async for _chunk in client._astream([HumanMessage("hi")]):
        pass

    assert len(await llm_ledger.rows()) == len(wire.requests) == 2


async def test_a_client_that_names_no_model_is_said_to_have_none(
    llm_ledger: LedgerRecorder,
) -> None:
    class _Nameless(RecordedChatModel, _Script):
        """Keeps its model under a name of its own, as LangChain's fakes do."""

    await _Nameless(chunks=[_words("ok", usage=(10, 1))]).ainvoke("hi")

    assert (await llm_ledger.row()).model_requested == "unknown"


async def test_a_bare_call_on_a_client_is_recorded_however_it_is_wrapped(
    wire: ModelWire, llm_ledger: LedgerRecorder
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

    rows = await llm_ledger.rows()
    assert len(rows) == len(wire.requests) == 5
    assert {row.user_id for row in rows} == {USER}


@pytest.mark.regression
async def test_a_client_rebuilt_for_a_runs_own_model_still_records(
    wire: ModelWire, llm_ledger: LedgerRecorder, monkeypatch: pytest.MonkeyPatch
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

    row = await llm_ledger.row()
    assert row.model_requested == "gpt-5.6-luna"


# --- requests that never answer ------------------------------------------------ #


async def test_every_refused_request_is_its_own_error_row(
    wire: ModelWire, llm_ledger: LedgerRecorder
) -> None:
    """A retry is another request: an outage must read as every call the provider dropped."""
    wire.refuse_with = 400

    with pytest.raises(Exception, match="refused"):
        await ainvoke_llm(
            _openai_chat(wire, True), "hi", config=metered_config(USER), label="chatbot"
        )

    rows = await llm_ledger.rows()
    assert len(rows) == len(wire.requests) == 1
    assert (rows[0].status, rows[0].error_family) == ("error", "invalid_request")
    assert (rows[0].cost_usd, rows[0].input_tokens, rows[0].user_id) == (0.0, 0, USER)


@pytest.mark.parametrize("streaming", [True, False], ids=["streamed", "whole"])
async def test_a_call_its_caller_gave_up_on_leaves_a_cancelled_row(
    wire: ModelWire, llm_ledger: LedgerRecorder, streaming: bool
) -> None:
    """A deadline or a Stop ends our side only; without a row nothing shows the provider was paid."""
    wire.answering.clear()

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.5):
            await _openai_direct(wire, streaming).ainvoke("hi")

    row = await llm_ledger.row()
    assert (row.status, row.error_family) == ("error", "cancelled")


async def test_a_stream_its_reader_leaves_after_the_usage_arrived_is_still_paid_for(
    wire: ModelWire, llm_ledger: LedgerRecorder
) -> None:
    stream = cast("AsyncGenerator[AIMessageChunk]", _openai_direct(wire, True).astream("hi"))
    async for chunk in stream:
        if chunk.usage_metadata:
            break
    await stream.aclose()
    # LangChain leaves the client's own stream to the loop's finalizer, a few turns away.
    await llm_ledger.written()

    row = await llm_ledger.row()
    assert (row.status, row.input_tokens) == ("ok", USAGE.input_tokens)


@pytest.mark.parametrize("call", ["invoke", "stream"])
def test_a_sync_call_is_refused_before_it_costs_anything(wire: ModelWire, call: str) -> None:
    """There is no loop to write its row on, so it would be spend nobody sees."""
    client = _openai_direct(wire, False)

    with pytest.raises(SyncModelCallError, match="ChatOpenAIDirect is async only: await it"):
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
def test_openrouter_helper_defaults_reasoning_off() -> None:
    helper = one_shot_client(
        LLMProviderName.OPENROUTER,
        "some-model",
        use=ModelUse.HELPER,
        temperature=0.1,
        reasoning=None,
    )
    judge = one_shot_client(
        LLMProviderName.OPENROUTER,
        "some-model",
        use=ModelUse.JUDGE,
        temperature=0.1,
        reasoning=None,
    )
    light = one_shot_client(
        LLMProviderName.OPENROUTER,
        "some-model",
        use=ModelUse.HELPER,
        temperature=0.1,
        reasoning=ReasoningLevel.LIGHT,
    )

    assert getattr(helper, "reasoning", None) == {"effort": "none"}
    assert getattr(judge, "reasoning", None) is None
    assert getattr(light, "reasoning", None) == {"effort": "minimal"}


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
    wire: ModelWire, llm_ledger: LedgerRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm_client, "LLM_FIRST_CHUNK_DEADLINE_SECONDS", 0.3)
    monkeypatch.setattr(llm_client, "LLM_RETRY_MAX_ATTEMPTS", 1)
    wire.answering.clear()

    with pytest.raises(LLMStallError):
        await llm_client.with_llm_retry(_openai_direct(wire, True), max_attempts=1).ainvoke("hi")

    row = await llm_ledger.row()
    assert row.error_family == "cancelled"
