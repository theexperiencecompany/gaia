"""Every way GAIA reaches a model writes exactly one correct llm_calls row, whoever made the call.

The real production clients run against one loopback provider (tests/model_wire.py); only the
ledger insert and the Redis budget counters are fakes. A fold summary, a tool digest, a document
chunk summary, a JEV decision and an embedding all cost money with no row before December 2026.
"""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from datetime import date
from unittest.mock import AsyncMock, patch

from langchain.agents.middleware.types import AgentState
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig, RunnableLambda
import pytest

from app.agents.llm import client as llm_client
from app.agents.llm.client import LLMInvokeOptions, ainvoke_llm, metered_config, resolve_model
from app.agents.middleware.compaction import (
    CompactionPolicy,
    ToolOutput,
    Workspace,
    compact_tool_output,
)
from app.agents.middleware.summarization import WorkspaceArchivingSummarizationMiddleware
from app.config.settings import settings
from app.constants.chat import ConversationSource
from app.constants.llm_ledger import LlmJob, LlmStep
from app.db.repositories.llm_calls import llm_calls_repository
from app.embeddings import hosted
from app.models.llm_call_models import LLMCallDocument, ModelCallSpend
from app.models.openui_artifact_models import ArtifactKind
from app.services import llm_metering
from app.services.conversation.ack import decide_reaction
from app.services.files.file_utils import DocumentProcessor
from app.services.hil import jev_client
from app.services.openui_artifacts.generate import ArtifactRequest, generate_reply
from app.services.providers.provider_credentials_service import ProviderConfig
from tests.model_wire import USAGE, ModelWire

USER = "6a40d2f0c1b2a3d4e5f60718"
CONVERSATION = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"

#: The config an executor's graph nodes run under, as build_agent_config and LangGraph leave it.
RUN: RunnableConfig = {
    "configurable": {
        "user_id": USER,
        "conversation_id": CONVERSATION,
        "thread_id": f"executor_{CONVERSATION}",
        "root_request_id": "req-1",
        "conversation_source": "web",
        "agent_name": "executor_agent",
    },
    "metadata": {"llm_label": "executor_agent"},
}


class _Offline:
    """One token per character, so no tokenizer file is fetched."""

    def encode_ordinary(self, text: str) -> list[int]:
        return [ord(letter) for letter in text]


@pytest.fixture
def wire() -> Iterator[ModelWire]:
    with ModelWire() as server:
        yield server


@pytest.fixture
def ledger() -> Iterator[AsyncMock]:
    """Collect the rows the recorder inserts."""

    async def stored(doc: LLMCallDocument) -> LLMCallDocument:
        return doc

    with patch.object(llm_calls_repository, "create", AsyncMock(side_effect=stored)) as create:
        yield create


@pytest.fixture
def budget() -> Iterator[AsyncMock]:
    """Stand in for the Redis budget counters."""
    with patch.object(llm_metering, "record_model_call_usage", AsyncMock()) as record:
        yield record


@pytest.fixture(autouse=True)
def _real_clients_on_the_wire(
    wire: ModelWire, budget: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Point every production client factory at the loopback provider."""
    for var in ("LANGCHAIN_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(settings, "GAIA_SIM_MODE", True)
    monkeypatch.setattr(settings, "OPENROUTER_BASE_URL", wire.base_url)
    monkeypatch.setattr(
        jev_client,
        "resolve",
        AsyncMock(return_value=ProviderConfig(api_key="sk-or", base_url=wire.base_url, model=None)),
    )
    monkeypatch.setattr("tiktoken.encoding_for_model", lambda _model: _Offline())
    llm_client._sim_llm.cache_clear()
    yield
    llm_client._sim_llm.cache_clear()


async def _under(config: RunnableConfig, call: Callable[[], Awaitable[object]]) -> None:
    """Run call the way a graph node runs: with config as the ambient run config."""

    async def node(_state: object) -> None:
        await call()

    await RunnableLambda(node).ainvoke(None, config)


async def _rows(ledger: AsyncMock) -> list[LLMCallDocument]:
    """Let the spawned inserts finish and return every row written."""
    pending = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}
    if pending:
        await asyncio.wait(pending, timeout=5)
    return [call.args[0] for call in ledger.await_args_list]


async def _agent_step() -> None:
    await ainvoke_llm(
        resolve_model(),
        [HumanMessage("hi")],
        config=RUN,
        label="executor_agent",
        options=LLMInvokeOptions(meter_auxiliary=False),
    )


async def _one_shot() -> None:
    await ainvoke_llm(
        resolve_model(), [HumanMessage("hi")], config=metered_config(USER), label="chatbot"
    )


async def _fold() -> None:
    fold = WorkspaceArchivingSummarizationMiddleware(
        model=resolve_model(),
        trigger=("messages", 4),
        keep=("messages", 2),
        archive=None,
    )
    history: list[AnyMessage] = [AIMessage(content=f"step {i}", id=f"m{i}") for i in range(8)]
    assert await fold.afold(AgentState[object](messages=history), RUN) is not None


async def _digest() -> None:
    digested = await compact_tool_output(
        output=ToolOutput(content="x" * 5000, tool_name="run_query", tool_call_id="c1"),
        workspace=Workspace(user_id=None, conversation_id=None),
        policy=CompactionPolicy(max_output_chars=1000, compaction_threshold=0.4),
        context_usage=0.5,
        summary_llm=resolve_model().with_config(configurable=RUN["configurable"]),
    )
    assert digested is not None


async def _document_chunk() -> None:
    await DocumentProcessor(USER)._summarize_chunks(["a page of a contract"])


async def _reaction() -> None:
    await decide_reaction("thanks!", "Sent it.", ConversationSource.WEB)


async def _query_embedding() -> None:
    await hosted.embed_query("where do I live")


async def _document_embedding() -> None:
    await hosted.embed_documents(["the user lives in Pune"])


async def _artifact() -> None:
    await generate_reply(
        ArtifactRequest(
            kind=ArtifactKind.REPORT,
            brief="A report",
            user_id=USER,
            conversation_id=CONVERSATION,
            today=date(2026, 12, 23),
        ),
        "A report",
    )


_IN_THE_TOOL_NODE: RunnableConfig = {
    **RUN,
    "metadata": {**RUN["metadata"], "langgraph_node": "tools"},
}


@pytest.mark.integration
@pytest.mark.regression
@pytest.mark.parametrize(
    ("route", "config"),
    [
        pytest.param(_fold, RUN, id="fold-summary"),
        pytest.param(_digest, _IN_THE_TOOL_NODE, id="tool-digest"),
        pytest.param(_document_chunk, RUN, id="document-chunk"),
        pytest.param(_reaction, RUN, id="jev-decision"),
        pytest.param(_query_embedding, RUN, id="query-embedding"),
        pytest.param(_document_embedding, RUN, id="document-embedding"),
    ],
)
async def test_a_call_no_middleware_sees_still_writes_its_row(
    route: Callable[[], Awaitable[None]], config: RunnableConfig, ledger: AsyncMock, wire: ModelWire
) -> None:
    """Folds and digests alone were 14-41% of sampled spend in December 2026, with no row at all."""
    await _under(config, route)

    [row] = await _rows(ledger)
    assert len(wire.requests) == 1
    assert row.input_tokens == USAGE.input_tokens
    assert row.user_id == USER
    assert row.charge_to_budget is False


@pytest.mark.integration
@pytest.mark.regression
async def test_an_agent_step_writes_its_row_without_the_accounting_middleware(
    ledger: AsyncMock, budget: AsyncMock
) -> None:
    await _under(RUN, _agent_step)

    [row] = await _rows(ledger)
    assert (row.agent_name, row.user_id, row.conversation_id) == (
        "executor_agent",
        USER,
        CONVERSATION,
    )
    assert row.charge_to_budget is True
    budget.assert_awaited_once_with(
        USER,
        ModelCallSpend(
            cost=USAGE.cost,
            input_tokens=USAGE.input_tokens,
            output_tokens=USAGE.output_tokens,
            cached_tokens=USAGE.cached_tokens,
            reasoning_tokens=USAGE.reasoning_tokens,
        ),
        "req-1",
    )


@pytest.mark.integration
@pytest.mark.parametrize("route", [_one_shot, _artifact], ids=["one-shot", "artifact"])
async def test_a_call_that_always_had_a_row_still_has_exactly_one(
    route: Callable[[], Awaitable[None]], ledger: AsyncMock
) -> None:
    await _under(RUN, route)

    [row] = await _rows(ledger)
    assert row.input_tokens == USAGE.input_tokens
    assert row.cached_tokens == USAGE.cached_tokens
    assert row.output_tokens == USAGE.output_tokens
    assert row.user_id == USER


# --- what each row says the call was for ----------------------------------------- #

_THREAD_RUN: RunnableConfig = {
    **RUN,
    "configurable": {**RUN["configurable"], "job": LlmJob.EMAIL_THREAD},
}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("route", "node", "job", "step", "agent"),
    [
        pytest.param(
            _agent_step,
            "agent",
            LlmJob.EMAIL_THREAD,
            LlmStep.REPLY,
            "executor_agent",
            id="agent-step",
        ),
        pytest.param(
            _fold, "agent", LlmJob.EMAIL_THREAD, LlmStep.FOLD, "executor_agent", id="fold"
        ),
        pytest.param(
            _digest, "tools", LlmJob.EMAIL_THREAD, LlmStep.DIGEST, "executor_agent", id="digest"
        ),
        pytest.param(
            _query_embedding,
            "tools",
            LlmJob.EMAIL_THREAD,
            LlmStep.EMBEDDING,
            "embedding",
            id="query-embedding",
        ),
        pytest.param(
            _document_embedding,
            "tools",
            LlmJob.INDEXING,
            LlmStep.EMBEDDING,
            "embedding",
            id="document-embedding",
        ),
        pytest.param(
            _reaction, "tools", LlmJob.EMAIL_THREAD, LlmStep.JUDGE, "reaction_ack", id="jev"
        ),
        pytest.param(
            _artifact,
            "tools",
            LlmJob.EMAIL_THREAD,
            LlmStep.ARTIFACT,
            "create_artifact",
            id="artifact",
        ),
        pytest.param(
            _document_chunk,
            "tools",
            LlmJob.EMAIL_THREAD,
            LlmStep.ONE_SHOT,
            "file_chunk_summary",
            id="document-chunk",
        ),
    ],
)
async def test_the_row_says_which_job_and_which_step(
    route: Callable[[], Awaitable[None]],
    node: str,
    job: LlmJob,
    step: LlmStep,
    agent: str,
    ledger: AsyncMock,
) -> None:
    config: RunnableConfig = {
        **_THREAD_RUN,
        "metadata": {**RUN["metadata"], "langgraph_node": node},
    }

    await _under(config, route)

    [row] = await _rows(ledger)
    assert (row.job, row.step, row.agent_name) == (job, step, agent)


@pytest.mark.integration
@pytest.mark.parametrize("route", [_agent_step, _fold, _artifact], ids=["step", "fold", "artifact"])
async def test_the_row_carries_the_cache_writes_and_what_the_input_was_made_of(
    route: Callable[[], Awaitable[None]], ledger: AsyncMock
) -> None:
    await _under(RUN, route)

    [row] = await _rows(ledger)
    assert row.cache_write_tokens == USAGE.cache_write_tokens
    parts = (row.tool_schema_tokens, row.static_prompt_tokens, row.new_content_tokens)
    assert None not in parts
    assert sum(part or 0 for part in parts) <= USAGE.input_tokens


@pytest.mark.integration
async def test_a_call_nothing_explains_is_recorded_and_reported(ledger: AsyncMock) -> None:
    """The next caller to forget everything still cannot hide what it spent."""
    with patch.object(llm_metering.log, "error") as errored:
        await resolve_model().ainvoke("hi")
        [row] = await _rows(ledger)

    assert (row.job, row.step, row.user_id) == ("unattributed", "unattributed", None)
    assert row.input_tokens == USAGE.input_tokens
    assert any("unattributed" in call.args[0] for call in errored.call_args_list)
