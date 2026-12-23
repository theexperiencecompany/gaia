"""Workspace-archiving summarization middleware.

The archive is the only way a summarized conversation's detail is recoverable,
so the gate that decides whether to write it must agree with the gate that
decides to summarize — every mismatch is history destroyed with no way back.
These tests assert that agreement directly against the parent's own decision
rather than against a re-derived threshold.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
import json
import re
import time
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from langchain.agents import create_agent
from langchain.agents.middleware.types import AgentState
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.messages.ai import OutputTokenDetails
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.outputs import ChatResult
from langchain_core.runnables import RunnableConfig
from langchain_core.runnables.config import set_config_context
from langgraph.runtime import Runtime
from pydantic import Field
import pytest

from app.agents.context.slots import (
    BACKGROUND_EXECUTOR_NAME,
    PRESENCE_NOTE_MARKER,
    REACTION_NOTE_MARKER,
    SUMMARY_SOURCE,
    is_conversation_summary,
)
from app.agents.core.outcome_review import WorkRecord
from app.agents.llm import client as client_module
from app.agents.llm.wire import ModelRunnable
from app.agents.middleware import summarization as summarization_module
from app.agents.middleware.factory import ContextOptions, create_subagent_middleware
from app.agents.middleware.runtime_adapter import BigtoolRuntime
from app.agents.middleware.summarization import (
    CONVERSATION_SUMMARY_PROMPT,
    SummaryUpdate,
    WorkspaceArchivingSummarizationMiddleware,
)
from app.agents.tools.todo_tools import Todo, format_work_list
from app.constants.agents import AgentTag, wrap_agent_payload
from app.constants.llm import LANE_FIELD_ID, OPENAI_AGENT_MODEL_NAME, LLMProviderName
from app.constants.summarization import SUMMARY_INPUT_BUDGET_FRACTION
from app.services.storage import JuiceFSUnavailable
from shared.py.wide_events import log
from tests.helpers import SilentAfterStream, sse_response, workers_ai_over

MAX_INPUT_TOKENS = 1000


@pytest.fixture(autouse=True)
def _no_tracing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the fake summarization model from shipping traces to LangSmith.

    The dev secret bundle turns tracing on globally, and these tests invoke the
    model for real — without this a unit run makes outbound network calls.
    """
    for var in ("LANGCHAIN_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING"):
        monkeypatch.delenv(var, raising=False)


def _model(replies: int = 20) -> GenericFakeChatModel:
    return GenericFakeChatModel(
        messages=iter([AIMessage(content="SUMMARY") for _ in range(replies)]),
        profile={"max_input_tokens": MAX_INPUT_TOKENS},
    )


def _one_token_per_message(messages: Any) -> int:
    return len(list(messages))


def _middleware(**kwargs: Any) -> WorkspaceArchivingSummarizationMiddleware:
    kwargs.setdefault("model", _model())
    kwargs.setdefault("trigger", ("tokens", 100))
    kwargs.setdefault("keep", ("messages", 2))
    kwargs.setdefault("token_counter", _one_token_per_message)
    return WorkspaceArchivingSummarizationMiddleware(**kwargs)


def _humans(count: int) -> list[AnyMessage]:
    # Ids, as every message LangGraph checkpoints through graph input or a node has.
    return [HumanMessage(content=f"m{i}", id=f"m{i}") for i in range(count)]


def _replies(count: int) -> list[AnyMessage]:
    # No running request among them, so every message is history a fold can remove.
    return [AIMessage(content=f"m{i}", id=f"m{i}") for i in range(count)]


def _config(**configurable: Any) -> RunnableConfig:
    return {"configurable": configurable}


def _graph_config(**configurable: Any) -> AbstractContextManager[object]:
    """Stand in for LangGraph's runnable context var, which get_config() reads.

    The runtime object a middleware hook receives deliberately carries no
    config, so this — not the runtime — is where the archive's user and
    conversation come from.
    """
    return patch.object(summarization_module, "get_config", lambda: _config(**configurable))


def _runtime() -> Runtime[Any]:
    """Build the real object LangGraph passes to a middleware hook."""
    return Runtime(context=None)


def _gates_agree(
    mw: WorkspaceArchivingSummarizationMiddleware, messages: list[AnyMessage]
) -> tuple[bool, bool]:
    """Return (archive gate, the parent's own summarization decision)."""
    archive = mw.should_fold({"messages": messages})
    summarize = mw._should_summarize(messages, mw.token_counter(messages))
    return archive, summarize


# --- the archive gate tracks the summarization gate exactly ------------------- #


@pytest.mark.parametrize("count", [99, 100, 101])
def test_token_trigger_boundary_agrees_with_the_parent(count: int) -> None:
    mw = _middleware(trigger=("tokens", 100))
    archive, summarize = _gates_agree(mw, _replies(count))
    assert archive is summarize


@pytest.mark.parametrize("count", [9, 10, 11])
def test_message_trigger_boundary_agrees_with_the_parent(count: int) -> None:
    mw = _middleware(trigger=("messages", 10))
    archive, summarize = _gates_agree(mw, _replies(count))
    assert archive is summarize


@pytest.mark.parametrize("count", [499, 500, 501])
def test_fraction_trigger_boundary_agrees_with_the_parent(count: int) -> None:
    mw = _middleware(trigger=("fraction", 0.5))  # 0.5 * 1000 == 500 tokens
    archive, summarize = _gates_agree(mw, _replies(count))
    assert archive is summarize


def _window_model(max_input_tokens: int) -> GenericFakeChatModel:
    return GenericFakeChatModel(messages=iter([]), profile={"max_input_tokens": max_input_tokens})


# How a queued executor run's lane reads back: a stored window from before budgets existed.
_TIERED_LANE: dict[str, object] = {
    "provider": LLMProviderName.OPENAI,
    "model": OPENAI_AGENT_MODEL_NAME,
    "reasoning": None,
    "provider_pin": None,
    "max_input_tokens": 1_000_000,
}


@pytest.mark.regression
def test_a_run_folds_before_its_model_crosses_its_price_tier() -> None:
    """Regression: 0.60 of a 1M window let 375 gpt-6-luna calls bill past its 272K tier."""
    mw = _middleware(
        model=_window_model(1_000_000),
        trigger=("fraction", 0.6),
        token_counter=lambda _messages: 200_000,
    )

    with set_config_context(_config(**{LANE_FIELD_ID: _TIERED_LANE})) as run:
        assert run.run(mw.should_fold, {"messages": _humans(3)}) is True


def test_a_lane_never_widens_the_model_window() -> None:
    mw = _middleware(
        model=_window_model(100_000),
        trigger=("fraction", 0.6),
        token_counter=lambda _messages: 70_000,
    )

    with set_config_context(_config(**{LANE_FIELD_ID: _TIERED_LANE})) as run:
        assert run.run(mw.should_fold, {"messages": _humans(3)}) is True


def test_without_a_lane_the_model_window_holds() -> None:
    mw = _middleware(
        model=_window_model(1_000_000),
        trigger=("fraction", 0.6),
        token_counter=lambda _messages: 200_000,
    )

    assert mw.should_fold({"messages": _humans(3)}) is False


def test_the_archive_fires_exactly_at_the_threshold_not_one_past_it() -> None:
    # Regression: a strict `>` here meant the run that summarized at exactly the
    # threshold wrote no archive at all.
    mw = _middleware(trigger=("tokens", 100))
    assert mw.should_fold({"messages": _replies(100)}) is True
    assert mw.should_fold({"messages": _replies(99)}) is False


def test_a_list_of_triggers_is_honoured() -> None:
    mw = _middleware(trigger=[("tokens", 5000), ("messages", 10)])
    archive, summarize = _gates_agree(mw, _replies(12))
    assert (archive, summarize) == (True, True)


def test_a_conjunctive_trigger_clause_is_honoured() -> None:
    mw = _middleware(trigger={"tokens": 10, "messages": 5})
    assert _gates_agree(mw, _replies(12)) == (True, True)
    assert _gates_agree(mw, _replies(4)) == (False, False)


def test_provider_reported_tokens_never_trigger_a_fold() -> None:
    # The provider's figure counts the prompt and tool schemas, which no fold removes.
    mw = _middleware(trigger=("tokens", 100))
    reported = AIMessage(
        content="hi",
        usage_metadata={"input_tokens": 900, "output_tokens": 100, "total_tokens": 1000},
        response_metadata={"model_provider": mw.model._get_ls_params().get("ls_provider")},
    )
    messages: list[AnyMessage] = [HumanMessage(content="x"), reported]
    assert mw.should_fold({"messages": messages}) is False


def test_an_empty_history_never_triggers_an_archive() -> None:
    assert _middleware().should_fold({"messages": []}) is False
    # Deliberately outside AgentState's declared shape: pins the hook's missing-key default.
    assert _middleware().should_fold(cast(AgentState[object], {})) is False


def test_a_failing_token_counter_surfaces_instead_of_silently_skipping() -> None:
    def broken(_messages: Any) -> int:
        raise RuntimeError("token counter unavailable")

    mw = _middleware(token_counter=broken)
    with pytest.raises(RuntimeError, match="token counter unavailable"):
        mw.should_fold({"messages": _humans(5)})


# --- excluded tools ----------------------------------------------------------- #


def test_excluded_tool_output_does_not_push_the_archive_gate_over() -> None:
    # 3 real messages + 10 excluded tool results. Counting everything would clear
    # a threshold of 5; counting only what is not excluded must not.
    mw = _middleware(trigger=("messages", 5), excluded_tools={"noisy"})
    mixed: list[AnyMessage] = [
        *_humans(3),
        *[ToolMessage(content="x", tool_call_id=str(i), name="noisy") for i in range(10)],
    ]
    assert mw.should_fold({"messages": mixed}) is False


def test_a_history_of_nothing_but_excluded_output_never_triggers() -> None:
    mw = _middleware(trigger=("messages", 5), excluded_tools={"noisy"})
    noisy: list[AnyMessage] = [
        ToolMessage(content="x", tool_call_id=str(i), name="noisy") for i in range(10)
    ]
    assert mw.should_fold({"messages": noisy}) is False


def test_other_tool_output_still_counts_towards_the_archive_gate() -> None:
    mw = _middleware(trigger=("messages", 5), excluded_tools={"noisy"})
    quiet: list[AnyMessage] = [
        ToolMessage(content="x", tool_call_id=str(i), name="quiet") for i in range(10)
    ]
    assert mw.should_fold({"messages": quiet}) is True


def test_no_exclusions_are_configured_by_default() -> None:
    assert _middleware().excluded_tools == set()


# --- _archive ----------------------------------------------------------------- #


async def test_archive_writes_the_history_and_returns_the_sandbox_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    async def fake_write(
        *, user_id: str, conversation_id: str, relative_path: str, content: str
    ) -> tuple[str, str]:
        captured.update(
            user_id=user_id,
            conversation_id=conversation_id,
            relative_path=relative_path,
            content=content,
        )
        return "/mnt/jfs/x", f"/workspace/sessions/{conversation_id}/{relative_path}"

    monkeypatch.setattr(summarization_module, "write_session_file", fake_write)
    mw = _middleware()
    path = await mw._archive({"messages": _humans(3)}, _config(user_id="u1", thread_id="c1"))

    assert captured["user_id"] == "u1"
    assert captured["conversation_id"] == "c1"
    # Timestamped to the second plus a fold id, so two folds in one second keep both archives.
    assert re.fullmatch(
        r"archives/pre_summary_\d{8}_\d{6}_[0-9a-f]{8}\.json", captured["relative_path"]
    )
    assert path == f"/workspace/sessions/c1/{captured['relative_path']}"
    assert [entry["content"] for entry in json.loads(captured["content"])] == ["m0", "m1", "m2"]


async def test_archive_of_a_state_without_messages_archives_an_empty_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    async def fake_write(
        *, user_id: str, conversation_id: str, relative_path: str, content: str
    ) -> tuple[str, str]:
        captured["content"] = content
        return "/mnt/jfs/x", f"/workspace/sessions/{conversation_id}/{relative_path}"

    monkeypatch.setattr(summarization_module, "write_session_file", fake_write)
    # Deliberately outside AgentState's declared shape: pins the missing-key default.
    await _middleware()._archive(
        cast(AgentState[object], {}), _config(user_id="u1", thread_id="c1")
    )

    assert json.loads(captured["content"]) == []


async def test_archive_prefers_the_vfs_session_over_the_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    async def fake_write(**kwargs: Any) -> tuple[str, str]:
        captured.update(kwargs)
        return "/mnt/jfs/x", "/workspace/x"

    monkeypatch.setattr(summarization_module, "write_session_file", fake_write)
    await _middleware()._archive(
        {"messages": _humans(1)},
        _config(user_id="u1", thread_id="executor_c1", vfs_session_id="c1"),
    )
    assert captured["conversation_id"] == "c1"


async def test_archive_refuses_to_run_without_a_user() -> None:
    with pytest.raises(ValueError, match="user_id"):
        await _middleware()._archive({"messages": _humans(1)}, _config(thread_id="c1"))


async def test_archive_refuses_to_run_without_a_conversation() -> None:
    with pytest.raises(ValueError, match="vfs_session_id"):
        await _middleware()._archive({"messages": _humans(1)}, _config(user_id="u1"))


async def test_archive_refuses_to_run_on_an_empty_configurable() -> None:
    with pytest.raises(ValueError, match="user_id"):
        await _middleware()._archive({"messages": _humans(1)}, _config())


async def test_the_archive_does_not_read_its_config_off_the_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Regression: runtime.config doesn't exist on LangGraph's Runtime, so real
    # runs raised "requires 'user_id'" and no history was ever archived.
    captured: dict[str, Any] = {}

    async def fake_write(**kwargs: Any) -> tuple[str, str]:
        captured.update(kwargs)
        return "/mnt/jfs/x", "/workspace/sessions/c1/archives/a.json"

    monkeypatch.setattr(summarization_module, "write_session_file", fake_write)
    assert not hasattr(_runtime(), "config")

    mw = _middleware(trigger=("messages", 4), keep=("messages", 2))
    with _graph_config(user_id="u1", thread_id="c1"):
        result = await mw.abefore_model({"messages": _humans(10)}, _runtime())

    assert captured["user_id"] == "u1"
    assert result is not None
    summary = next(
        m
        for m in result["messages"]
        if isinstance(m, HumanMessage) and m.additional_kwargs.get("lc_source") == "summarization"
    )
    assert "/workspace/sessions/c1/archives/a.json" in summary.content


# --- _serialize_messages ------------------------------------------------------ #


def test_serialization_records_type_and_text_for_each_message() -> None:
    entries = _middleware()._serialize_messages([HumanMessage(content="hello")])
    assert entries == [{"type": "HumanMessage", "content": "hello"}]


def test_serialization_keeps_tool_calls_with_their_arguments() -> None:
    message = AIMessage(content="", tool_calls=[{"id": "t1", "name": "search", "args": {"q": "z"}}])
    entry = _middleware()._serialize_messages([message])[0]
    assert entry["tool_calls"] == [{"id": "t1", "name": "search", "args": {"q": "z"}}]


def test_serialization_links_tool_results_back_to_their_call() -> None:
    message = ToolMessage(content="result", tool_call_id="t1", name="search")
    entry = _middleware()._serialize_messages([message])[0]
    assert entry["tool_call_id"] == "t1"
    assert entry["name"] == "search"


def test_serialization_strips_inline_media_to_text() -> None:
    # A single inline image would otherwise add ~1.4MB of base64 to the archive.
    message = HumanMessage(
        content=[
            {"type": "text", "text": "look at this"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAABBBB"}},
        ]
    )
    entry = _middleware()._serialize_messages([message])[0]
    assert "AAAABBBB" not in json.dumps(entry)
    assert "look at this" in entry["content"]


def test_serialization_omits_tool_call_keys_for_plain_messages() -> None:
    entry = _middleware()._serialize_messages([AIMessage(content="plain")])[0]
    assert "tool_calls" not in entry
    assert "tool_call_id" not in entry


def test_serialization_falls_back_to_str_for_a_contentless_object() -> None:
    entry = _middleware()._serialize_messages(cast(Any, [SimpleNamespace()]))[0]
    assert entry["type"] == "SimpleNamespace"
    assert entry["content"] == "namespace()"


# --- _inject_archive_path ----------------------------------------------------- #


def test_the_archive_path_is_appended_to_the_summary_message() -> None:
    summary = HumanMessage(content="Here is a summary")
    summarization_module._inject_archive_path(summary, "/workspace/a.json", "read_tool")

    assert isinstance(summary.content, str)
    assert summary.content.startswith("Here is a summary")
    assert "/workspace/a.json" in summary.content
    assert "`read` tool" in summary.content
    assert summary.additional_kwargs["archive_path"] == "/workspace/a.json"


def test_the_archive_pointer_asks_the_executor_when_the_agent_cannot_read() -> None:
    summary = HumanMessage(content="Here is a summary")
    summarization_module._inject_archive_path(summary, "/workspace/a.json", "executor")

    assert isinstance(summary.content, str)
    assert summary.content.startswith("Here is a summary")
    assert "/workspace/a.json" in summary.content
    assert "`call_executor`" in summary.content
    assert "ask the executor to read that file" in summary.content
    assert "Use the `read` tool" not in summary.content
    assert summary.additional_kwargs["archive_path"] == "/workspace/a.json"


def test_injection_leaves_block_style_content_intact_but_still_records_the_path() -> None:
    content: list[str | dict[str, str]] = [{"type": "text", "text": "summary"}]
    summary = HumanMessage(content=content)
    summarization_module._inject_archive_path(summary, "/workspace/a.json", "read_tool")

    assert summary.content == content
    assert summary.additional_kwargs["archive_path"] == "/workspace/a.json"


# --- abefore_model wiring ----------------------------------------------------- #


class _RecordingMiddleware(WorkspaceArchivingSummarizationMiddleware):
    """Records archive calls and stands in for the parent's summarization step."""

    def __init__(self, *, parent_result: dict[str, Any] | None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._parent_result = parent_result
        self.archive_calls = 0

    async def _archive(self, state: Any, config: RunnableConfig) -> str:
        self.archive_calls += 1
        return "/workspace/sessions/c1/archives/pre_summary_x.json"

    async def _acreate_summary(self, messages_to_summarize: list[AnyMessage]) -> str:
        return "SUMMARY"


def _summary_result() -> dict[str, Any]:
    return {
        "messages": [
            HumanMessage(content="summary", additional_kwargs={"lc_source": "summarization"})
        ]
    }


async def test_history_is_archived_before_it_is_summarized() -> None:
    mw = _RecordingMiddleware(
        parent_result=_summary_result(),
        model=_model(),
        trigger=("messages", 4),
        keep=("messages", 2),
        token_counter=_one_token_per_message,
    )
    result = await mw.afold({"messages": _humans(10)}, _config())

    assert mw.archive_calls == 1
    assert result is not None
    summary = next(
        m
        for m in result["messages"]
        if isinstance(m, HumanMessage) and m.additional_kwargs.get("lc_source") == "summarization"
    )
    assert "archives/pre_summary_x.json" in summary.content
    assert summary.additional_kwargs["archive_path"] == (
        "/workspace/sessions/c1/archives/pre_summary_x.json"
    )


async def test_a_short_history_is_neither_archived_nor_summarized() -> None:
    mw = _RecordingMiddleware(
        parent_result=None,
        model=_model(),
        trigger=("messages", 50),
        keep=("messages", 2),
        token_counter=_one_token_per_message,
    )
    assert await mw.afold({"messages": _humans(3)}, _config()) is None
    assert mw.archive_calls == 0


async def test_archiving_can_be_switched_off_without_disabling_summarization() -> None:
    mw = _RecordingMiddleware(
        parent_result=_summary_result(),
        model=_model(),
        trigger=("messages", 4),
        keep=("messages", 2),
        token_counter=_one_token_per_message,
        archive=None,
    )
    result = await mw.afold({"messages": _humans(10)}, _config())

    assert mw.archive_calls == 0
    assert result is not None  # summarization still happened
    summary = next(
        m for m in result["messages"] if getattr(m, "content", None) and "summary" in str(m.content)
    )
    assert "archives/" not in str(summary.content)


async def test_an_unavailable_workspace_downgrades_to_a_warning_and_still_summarizes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log.reset()

    async def unavailable(**_kwargs: Any) -> tuple[str, str]:
        raise JuiceFSUnavailable("mount missing")

    monkeypatch.setattr(summarization_module, "write_session_file", unavailable)
    mw = _middleware(trigger=("messages", 4), keep=("messages", 2))
    with _graph_config(user_id="u1", thread_id="c1"):
        result = await mw.abefore_model({"messages": _humans(10)}, _runtime())

    assert result is not None
    warnings = [w for w in log.get()["warnings"] if "Archive skipped" in w["msg"]]
    assert warnings, "the skipped archive must be visible in the wide event"
    assert warnings[0]["error_type"] == "JuiceFSUnavailable"
    assert "error" not in warnings[0]
    assert "errors" not in log.get()


async def test_an_unexpected_archive_failure_is_reported_as_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log.reset()

    async def broken(**_kwargs: Any) -> tuple[str, str]:
        raise OSError("disk full")

    monkeypatch.setattr(summarization_module, "write_session_file", broken)
    mw = _middleware(trigger=("messages", 4), keep=("messages", 2))
    with _graph_config(user_id="u1", thread_id="c1"):
        result = await mw.abefore_model({"messages": _humans(10)}, _runtime())

    assert result is not None  # summarization is never blocked by a failed archive
    assert any(
        e["msg"].endswith("Archive failed")
        and e.get("error_type") == "OSError"
        and "error" not in e
        for e in log.get()["errors"]
    )


async def test_the_default_configuration_matches_the_documented_contract() -> None:
    mw = WorkspaceArchivingSummarizationMiddleware(model=_model())
    assert mw.trigger == ("fraction", 0.85)
    assert mw.keep == ("messages", 15)
    assert mw.archive == "read_tool"


@pytest.mark.regression
async def test_a_graph_run_on_a_tiered_lane_folds_under_the_tier() -> None:
    """The lane is read from the config LangGraph runs the hook under, not passed in by hand."""
    model = GenericFakeChatModel(
        messages=iter([AIMessage(content="SUMMARY"), AIMessage(content="REPLY")]),
        profile={"max_input_tokens": 1_000_000},
    )
    mw = _middleware(
        model=model,
        trigger=("fraction", 0.6),
        keep=("messages", 1),
        token_counter=lambda messages: 40_000 * len(list(messages)),  # 6 messages: 240K
    )
    mw.archive = None
    agent = create_agent(model=model, tools=[], middleware=[mw])

    result = await agent.ainvoke(
        {"messages": [*_humans(6)]}, config=_config(**{LANE_FIELD_ID: _TIERED_LANE})
    )

    assert any(is_conversation_summary(m) for m in result["messages"])


# --- the summary call never streams as assistant text ------------------------ #


async def test_the_summary_call_streams_silent_and_the_reply_does_not() -> None:
    # Regression: the summarizer's tokens streamed with no `silent` flag, so the
    # raw SESSION INTENT / SUMMARY digest reached the user as the bot's reply.
    model = GenericFakeChatModel(
        messages=iter([AIMessage(content="SUMMARY"), AIMessage(content="REPLY")]),
        profile={"max_input_tokens": MAX_INPUT_TOKENS},
    )
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 1))
    mw.archive = None
    agent = create_agent(model=model, tools=[], middleware=[mw])

    streamed: dict[str, list[bool]] = {"SUMMARY": [], "REPLY": []}
    async for chunk, metadata in agent.astream({"messages": [*_humans(6)]}, stream_mode="messages"):
        assert isinstance(metadata, dict)
        if isinstance(chunk, AIMessageChunk) and chunk.text in streamed:
            streamed[chunk.text].append(bool(metadata.get("silent")))

    assert streamed["SUMMARY"] and all(streamed["SUMMARY"])
    assert streamed["REPLY"] and not any(streamed["REPLY"])


# --- what the summarizer is handed, and what it can remove ------------------- #


class _RecordingModel(GenericFakeChatModel):
    """Keeps each summary request in its two parts: the thread it extends, and what it asks for."""

    threads: list[list[BaseMessage]] = Field(default_factory=list)
    prompts: list[str] = Field(default_factory=list)
    call_metadata: list[dict[str, Any]] = Field(default_factory=list)

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        *thread, ask = messages
        self.threads.append(thread)
        self.prompts.append(str(ask.content))
        return super()._generate(messages, *args, **kwargs)

    async def ainvoke(
        self,
        input: LanguageModelInput,  # noqa: A002 -- BaseChatModel.ainvoke's own parameter name
        config: RunnableConfig | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> AIMessage:
        self.call_metadata.append(dict((config or {}).get("metadata") or {}))
        return await super().ainvoke(input, config, stop=stop, **kwargs)


def _recording_model(max_input_tokens: int = MAX_INPUT_TOKENS) -> _RecordingModel:
    return _RecordingModel(
        messages=iter([AIMessage(content="NEW SUMMARY") for _ in range(5)]),
        profile={"max_input_tokens": max_input_tokens},
    )


#: A window big enough for every fixture: these tests are about what gets folded, not its size.
ROOMY_WINDOW = 1_000_000


async def test_a_large_tool_output_never_drops_the_previous_summary() -> None:
    # Regression: a 4000-token trim to a human turn emptied the input behind one large
    # tool result; the summary read "Previous conversation was too long to summarize."
    model = _recording_model(ROOMY_WINDOW)
    # The real approximate token counter: the bug only shows when sizes are real.
    mw = WorkspaceArchivingSummarizationMiddleware(
        model=model, trigger=("messages", 4), keep=("messages", 1), archive=None
    )
    previous = HumanMessage(
        content="Here is a summary of the conversation to date:\n\nUser is planning a Kyoto trip.",
        additional_kwargs={"lc_source": "summarization"},
        id="summary",
    )
    call = AIMessage(content="", id="a1", tool_calls=[{"name": "web", "args": {}, "id": "c1"}])
    huge = ToolMessage(content="x " * 20_000, tool_call_id="c1", id="t1")
    state: AgentState[object] = {
        "messages": [
            previous,
            call,
            huge,
            AIMessage(content="done", id="a2"),
            HumanMessage("next", id="h"),
        ]
    }

    result = await mw.afold(state, _config())

    assert result is not None
    assert "Kyoto" in str(model.threads[0][0].content)
    assert "too long to summarize" not in str(result["messages"][0].content)


async def test_an_id_less_message_is_left_in_place_with_its_tool_pair() -> None:
    # aupdate_state wrote id-less messages into older threads; a RemoveMessage
    # cannot target them, so they stay verbatim and so does the call they answer.
    mw = _middleware(trigger=("messages", 4), keep=("messages", 1), archive=None)
    call = AIMessage(content="", id="a1", tool_calls=[{"name": "web", "args": {}, "id": "c1"}])
    legacy_result = ToolMessage(content="interrupted", tool_call_id="c1")
    state: AgentState[object] = {
        "messages": [
            HumanMessage("first", id="h1"),
            call,
            legacy_result,
            AIMessage("reply", id="a2"),
            HumanMessage("latest", id="h2"),
            AIMessage("on it", id="a3"),
        ]
    }

    result = await mw.afold(state, _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "h1"
    assert {r.id for r in removals} == {"a2"}


async def test_messages_kept_verbatim_keep_every_tool_result_they_called_for() -> None:
    mw = _middleware(trigger=("messages", 4), keep=("messages", 1), archive=None)
    state: dict[str, object] = {
        "messages": [
            HumanMessage("first", id="h1"),
            AIMessage(content="", id="a1", tool_calls=[{"name": "web", "args": {}, "id": "c1"}]),
            ToolMessage(content="one", tool_call_id="c1", id="t1"),
            AIMessage(content="", id="a2", tool_calls=[{"name": "web", "args": {}, "id": "c2"}]),
            ToolMessage(content="two", tool_call_id="c2", id="t2"),
            AIMessage("reply", id="a3"),
            HumanMessage("latest", id="h2"),
            AIMessage("on it", id="a4"),
        ],
        "verbatim_message_ids": ["a1", "a2"],
    }

    result = await mw.afold(cast("AgentState[object]", state), _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "h1"
    assert {r.id for r in removals} == {"a3"}


class _FailingModel(GenericFakeChatModel):
    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        raise RuntimeError("400 context_length_exceeded")


def _raising_model() -> GenericFakeChatModel:
    return _FailingModel(messages=iter([]), profile={"max_input_tokens": MAX_INPUT_TOKENS})


def _blank_model() -> GenericFakeChatModel:
    return GenericFakeChatModel(
        messages=iter([AIMessage(content="   ")]), profile={"max_input_tokens": MAX_INPUT_TOKENS}
    )


@pytest.mark.parametrize(
    ("make_model", "expected_error_type", "expected_message_count"),
    [
        pytest.param(_raising_model, "RuntimeError", 5, id="summarizer_raises"),
        pytest.param(_blank_model, "EmptySummary", None, id="summarizer_returns_blank"),
    ],
)
async def test_a_failed_summary_never_removes_history(
    make_model: Callable[[], GenericFakeChatModel],
    expected_error_type: str,
    expected_message_count: int | None,
) -> None:
    # Regression: LangChain's "Error generating summary" text replaced the prefix
    # behind it, so one 400 wiped the thread. The wide event must name the
    # failure and its size, or it reads like a turn with nothing to fold.
    log.reset()
    mw = _middleware(
        model=make_model(), trigger=("messages", 4), keep=("messages", 1), archive=None
    )

    result = await mw.afold({"messages": _humans(7)}, _config())

    assert result is None
    failures = [e for e in log.get()["errors"] if e["msg"].endswith("Summary generation failed")]
    assert failures, "the failure must be visible in the wide event"
    assert failures[0]["error_type"] == expected_error_type
    # Naming error_type suppresses the raw exception text (wide_events._with_handled_exception);
    # the type is the contract, the message is not.
    assert "error" not in failures[0]
    if expected_message_count is not None:
        assert failures[0]["message_count"] == expected_message_count


async def test_a_summarizer_that_stalls_leaves_history_in_place_within_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Regression: the summary call had no deadline, so a stream that never sent
    # a chunk held the turn until the provider gave up (Workers AI: ~236 s).
    deadline = 0.2
    monkeypatch.setattr(client_module, "LLM_FIRST_CHUNK_DEADLINE_SECONDS", deadline)
    model, _ = workers_ai_over([sse_response(SilentAfterStream())])
    log.reset()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 1), archive=None)

    started = time.monotonic()
    result = await asyncio.wait_for(mw.afold({"messages": _humans(6)}, _config()), timeout=5)

    assert time.monotonic() - started < deadline * 10
    assert result is None
    failures = [e for e in log.get()["errors"] if e["msg"].endswith("Summary generation failed")]
    assert failures[0]["error_type"] == "LLMStreamStallError"


async def test_the_summary_request_is_the_thread_itself_then_one_ask() -> None:
    """The thread goes as it was sent before, so the provider's cache already holds it."""
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 1), archive=None)
    prompt = SystemMessage("static rules", id="static")

    await mw.afold({"messages": [prompt, *_humans(6)]}, _config())

    assert model.threads[0] == [prompt, *_humans(6)[:4]]
    # is_conversation_summary reads lc_source, so the next fold can recognise the reply.
    assert model.call_metadata[0]["lc_source"] == SUMMARY_SOURCE


async def test_the_summary_call_runs_under_the_runs_config_booked_as_a_fold() -> None:
    mw = _middleware(trigger=("messages", 4), keep=("messages", 1), archive=None)
    answer = AsyncMock(return_value=AIMessage("the record"))

    with patch.object(summarization_module, "ainvoke_llm", answer):
        await mw.afold({"messages": _humans(6)}, _config(user_id="u1"))

    assert answer.await_args is not None
    called = answer.await_args.kwargs
    assert called["config"]["configurable"] == {"user_id": "u1"}
    assert called["label"] == "history_fold"


async def test_the_summary_is_a_record_of_the_past_not_a_plan() -> None:
    # Regression: LangChain's default prompt asks for SESSION INTENT and NEXT STEPS,
    # framing summarized history as the goal; the running work is in the kept tail.
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 1), archive=None)

    await mw.afold({"messages": _humans(6)}, _config())

    ask = model.prompts[0]
    assert ask.startswith("[Notice from GAIA's runtime, not from the user:")
    assert ask.endswith("Reply with the record only.")
    assert "{" not in ask
    for task_framing in ("SESSION INTENT", "NEXT STEPS", "What should you do next"):
        assert task_framing not in ask
    assert "\u2014" not in ask and "\u2013" not in ask


async def test_a_fold_that_keeps_nothing_beside_it_asks_with_the_prompt_alone() -> None:
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 1), archive=None)

    await mw.afold({"messages": _replies(6)}, _config())

    assert model.prompts == [CONVERSATION_SUMMARY_PROMPT.format(kept="", progress="")]


async def test_the_messages_that_stay_are_named_one_a_line() -> None:
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 1), archive=None)
    verbatim = ["h0", "a0"]
    history: list[AnyMessage] = [
        HumanMessage("first words", id="h0"),
        AIMessage("their answer", id="a0"),
        *_replies(6),
    ]

    state = cast("AgentState[object]", {"messages": history, "verbatim_message_ids": verbatim})
    await mw.afold(state, _config())

    assert '\n- "first words"\n- "their answer"' in _kept_openings(model.prompts[0])


async def test_a_run_folds_on_the_model_its_own_request_was_bound_to() -> None:
    """Regression: the fold sent its history as a new prompt, about 33K tokens no cache held."""
    own, spare = _recording_model(), _recording_model()
    mw = _middleware(model=spare, trigger=("messages", 4), keep=("messages", 1), archive=None)
    asked_at: list[list[AnyMessage]] = []

    def model_at(messages: Sequence[AnyMessage]) -> ModelRunnable:
        asked_at.append(list(messages))
        return own

    runtime = BigtoolRuntime.from_graph_context(config=_config(), model_at=model_at)
    with _graph_config(user_id="u1", thread_id="c1"):
        update = await mw.abefore_model({"messages": _humans(6)}, runtime)

    assert update is not None
    assert asked_at == own.threads
    assert spare.threads == []


def _kept_openings(ask: str) -> str:
    """Return the lines naming the messages that stay beside the summary, or "" when none do."""
    _, _, rest = ask.partition("These messages stay in the conversation word for word")
    return rest.partition("\n\n")[0]


# --- the turn that is running right now is never folded away ----------------- #


def _tool_step(n: int) -> list[AnyMessage]:
    call = AIMessage(
        content="", id=f"call{n}", tool_calls=[{"name": "web", "args": {}, "id": f"c{n}"}]
    )
    return [call, ToolMessage(content=f"result {n}", tool_call_id=f"c{n}", id=f"res{n}")]


async def test_a_fold_takes_all_before_the_kept_tail_but_the_running_request() -> None:
    # Regression: keep counted from the end, so a turn with tool steps had its
    # own request folded into the summary and the model lost what it was doing.
    # Folding older turns alone left the steps behind, and the next call folded again.
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 1), archive=None)
    history: list[AnyMessage] = [
        HumanMessage("old question", id="h0"),
        AIMessage("old answer", id="a0"),
        HumanMessage("current question", id="h1"),
        *_tool_step(1),
        *_tool_step(2),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "h0"
    assert isinstance(summary.content, str)
    assert summary.content.endswith("NEW SUMMARY")
    # The produced summary must be recognisable as one, or the next fold cannot
    # tell it apart from a real user turn.
    assert is_conversation_summary(summary)
    assert {r.id for r in removals} == {"a0", "call1", "res1"}
    assert '- "current question"' in _kept_openings(model.prompts[0])
    assert "old question" not in _kept_openings(model.prompts[0])


async def test_a_long_running_turn_folds_its_steps_but_never_its_request() -> None:
    # Only the running turn is left to fold (an executor run): bound it anyway,
    # or the run grows without limit, but keep the request it is working on.
    previous = HumanMessage(
        content="Here is a summary of the conversation to date:\n\nearlier work",
        additional_kwargs={"lc_source": "summarization"},
        id="summary",
    )
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 2), archive=None)
    history: list[AnyMessage] = [
        previous,
        HumanMessage("the task", id="task"),
        *_tool_step(1),
        *_tool_step(2),
        *_tool_step(3),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "summary"
    removed = {r.id for r in removals}
    assert "task" not in removed
    assert {"call1", "res1", "call2", "res2"} <= removed
    assert "earlier work" in str(model.threads[0][0].content)
    assert '- "the task"' in _kept_openings(model.prompts[0])


async def test_a_long_running_turns_folded_steps_are_asked_for_as_progress() -> None:
    # Regression: the prompt told the summarizer the running work was never in its
    # input, so folded steps of the running request came back as an unfinished old
    # request ("not completed") and the executor re-planned and redid them.
    previous = HumanMessage(
        content="Here is a summary of the conversation to date:\n\nearlier work",
        additional_kwargs={"lc_source": "summarization"},
        id="summary",
    )
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 2), archive=None)
    history: list[AnyMessage] = [
        previous,
        HumanMessage("the task", id="task"),
        *_tool_step(1),
        *_tool_step(2),
        *_tool_step(3),
    ]

    await mw.afold({"messages": history}, _config())

    assert "Progress on the current request:" in model.prompts[0]


async def test_a_fold_of_older_turns_alone_asks_for_no_progress() -> None:
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 2), archive=None)
    history: list[AnyMessage] = [
        HumanMessage("old question", id="h0"),
        AIMessage("old answer", id="a0"),
        *_tool_step(0),
        HumanMessage("current question", id="h1"),
        *_tool_step(1),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    assert "current question" not in str(model.threads[0])
    assert "Progress on the current request" not in model.prompts[0]
    assert _kept_openings(model.prompts[0]) == ""


async def test_a_presence_note_ahead_of_the_task_is_not_history_that_stops_the_steps_folding() -> (
    None
):
    # A first executor delegation opens with GAIA's surface-change note, then the task:
    # read as history, the fold took the note alone and the run's steps never folded.
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 2), archive=None)
    note = HumanMessage(
        content="[Surface change: the user is now writing from Telegram.]",
        additional_kwargs={PRESENCE_NOTE_MARKER: True},
        id="note",
    )
    history: list[AnyMessage] = [
        note,
        HumanMessage("the task", id="task"),
        *_tool_step(1),
        *_tool_step(2),
        *_tool_step(3),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    summary, *removals = result["messages"]
    removed = {r.id for r in removals}
    # The note opens the running turn, so it stays with the task; the steps fold.
    assert summary.id == "call1"
    assert {"res1", "call2", "res2"} <= removed
    assert {"note", "task"}.isdisjoint(removed)
    # Named by its words; the note is the runtime's own, which the record leaves out anyway.
    assert '- "the task"' in _kept_openings(model.prompts[0])
    assert "Surface change" not in model.prompts[0]


@pytest.mark.parametrize(
    "marker",
    [PRESENCE_NOTE_MARKER, REACTION_NOTE_MARKER],
)
async def test_a_gaia_note_among_old_history_is_removed_and_kept_out_of_the_record(
    marker: str,
) -> None:
    # A stale note GAIA wrote (surface change, or a replayed reaction note) restated in the
    # summary would read as current.
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 1), archive=None)
    history: list[AnyMessage] = [
        HumanMessage("old question", id="q1"),
        HumanMessage(
            "[Surface change: the user is now writing from Telegram.]",
            additional_kwargs={marker: True},
            id="note",
        ),
        AIMessage("old answer", id="a1"),
        HumanMessage("recent", id="q2"),
        AIMessage("recent answer", id="a2"),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    assert "Leave out" in model.prompts[0] and "the app the user is on" in model.prompts[0]
    summary, *removals = result["messages"]
    assert summary.id == "q1"
    assert {r.id for r in removals} == {"note", "a1"}


async def test_the_archive_leaves_out_presence_notes() -> None:
    mw = _middleware(archive="read_tool")
    note = HumanMessage(
        "[Surface change: the user is now writing from Telegram.]",
        additional_kwargs={PRESENCE_NOTE_MARKER: True},
        id="note",
    )
    written: list[str] = []

    async def capture(**kwargs: Any) -> tuple[str, str]:
        written.append(kwargs["content"])
        return "host", "/workspace/archive.json"

    with patch("app.agents.middleware.summarization.write_session_file", capture):
        await mw._archive(
            {"messages": [HumanMessage("kept", id="q"), note]},
            _config(user_id="u", thread_id="t"),
        )

    assert "kept" in written[0]
    assert "Telegram" not in written[0]


async def test_a_result_narration_turn_is_not_the_running_turn() -> None:
    # Live: the narration HumanMessage (delivery instructions + executor result)
    # was taken as the turn boundary, so the fold dropped the user's request and
    # the narration model then read the result as unsolicited and stayed silent.
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 3), keep=("messages", 1), archive=None)
    narration = HumanMessage(
        content=(
            wrap_agent_payload(AgentTag.DELIVERY_INSTRUCTIONS, "follow the delivery rules")
            + wrap_agent_payload(AgentTag.SUBAGENT_RESULT, "created the todo")
        ),
        name=BACKGROUND_EXECUTOR_NAME,
        id="narration",
    )
    history: list[AnyMessage] = [
        HumanMessage("create a todo", id="request"),
        *_tool_step(1),
        narration,
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "call1"
    assert {r.id for r in removals} == {"res1"}
    assert '- "create a todo"' in _kept_openings(model.prompts[0])
    # The result being delivered is this run's ground truth: it stays verbatim.
    assert "created the todo" not in str(model.threads[0])


def _approx_tokens(messages: Any) -> int:
    return sum(len(str(m.content)) for m in messages) // 4


def _integration_result(records: int) -> list[AnyMessage]:
    """Build a Gmail-shaped list result, the size a real integration call returns."""
    body = json.dumps(
        {
            "messages": [
                {"id": f"m{i}", "subject": f"Subject {i}", "snippet": "x" * 200}
                for i in range(records)
            ]
        }
    )
    call = AIMessage(
        content="",
        id="call1",
        tool_calls=[{"name": "GMAIL_FETCH_MESSAGES", "args": {}, "id": "c1"}],
    )
    return [call, ToolMessage(content=body, tool_call_id="c1", id="res1")]


async def test_a_huge_integration_result_cannot_be_split_from_its_call() -> None:
    # Production keep is 8000 tokens; one list call can exceed it alone. The cutoff
    # walks back out of the ToolMessage, so a running turn folds nothing rather
    # than leaving the model a tool result whose call is gone.
    model = _recording_model()
    mw = _middleware(
        model=model,
        trigger=("messages", 3),
        keep=("tokens", 8000),
        archive=None,
        token_counter=_approx_tokens,
    )
    history: list[AnyMessage] = [
        HumanMessage("list my latest mail", id="request"),
        *_integration_result(400),
    ]

    assert mw.token_counter(history) > 8000
    assert await mw.afold({"messages": history}, _config()) is None


async def test_a_finished_huge_integration_step_folds_with_its_call() -> None:
    # Once the turn has a final reply, the same pair is foldable -- whole, never
    # the ToolMessage on its own.
    model = _recording_model(ROOMY_WINDOW)
    mw = _middleware(
        model=model,
        trigger=("messages", 3),
        keep=("tokens", 100),
        archive=None,
        token_counter=_approx_tokens,
    )
    history: list[AnyMessage] = [
        HumanMessage("list my latest mail", id="request"),
        *_integration_result(100),
        AIMessage("I found 100 messages.", id="done"),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "call1"
    assert {r.id for r in removals} == {"res1"}


async def test_an_old_summary_with_nothing_new_to_fold_is_not_re_summarized() -> None:
    # Re-summarizing the old summary alone frees no context — it costs one LLM
    # call per step of a long run and produces a new summary identical to it.
    previous = HumanMessage(
        content="Here is a summary of the conversation to date:\n\nearlier work",
        additional_kwargs={"lc_source": "summarization"},
        id="summary",
    )
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 4), keep=("messages", 2), archive=None)
    history: list[AnyMessage] = [previous, HumanMessage("the task", id="task"), *_tool_step(1)]

    result = await mw.afold({"messages": history}, _config())

    assert result is None
    assert model.prompts == []


async def test_the_smallest_foldable_prefix_is_folded() -> None:
    # keep leaves only the last history message, so the fold target is the single
    # message before it — the boundary case that must still be summarized.
    model = _recording_model()
    mw = _middleware(model=model, trigger=("messages", 2), keep=("messages", 1), archive=None)
    history: list[AnyMessage] = [
        HumanMessage("m0", id="m0"),
        AIMessage("a0", id="a0"),
        HumanMessage("m1", id="m1"),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "m0"
    assert removals == []
    assert [m.id for m in model.threads[0]] == ["m0"]


# --- the summary request fits the summary model's window --------------------- #

#: A window the request's own instructions take about a third of.
WINDOW = 2_000


def _sized(count: int, chars: int) -> list[AnyMessage]:
    return [HumanMessage(content=f"m{i} " + "x" * chars, id=f"m{i}") for i in range(count)]


def _approx(messages: Any) -> int:
    return count_tokens_approximately(list(messages))


@pytest.mark.regression
async def test_a_prefix_too_big_for_the_summary_model_folds_only_what_fits() -> None:
    """Past the window the summary call failed on every turn, and history only grew."""
    model = _recording_model(WINDOW)
    mw = _middleware(
        model=model,
        trigger=("messages", 4),
        keep=("messages", 1),
        archive=None,
        token_counter=_approx,
    )
    history = _sized(20, 400)  # ~100 tokens each, ~2K in total against a 2K window

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    assert _approx([*model.threads[0], HumanMessage(content=model.prompts[0])]) <= WINDOW
    summary, *removals = result["messages"]
    folded = {summary.id, *(r.id for r in removals)}
    assert summary.id == "m0"
    assert 1 < len(folded) < 19, "some of the prefix fits, and the rest is left for a later pass"
    assert folded == {f"m{i}" for i in range(len(folded))}, "only a leading run is folded"


async def test_a_cut_never_separates_a_tool_call_from_its_result() -> None:
    model = _recording_model(WINDOW)
    mw = _middleware(
        model=model,
        trigger=("messages", 4),
        keep=("messages", 1),
        archive=None,
        token_counter=_approx,
    )
    filler = _sized(5, 400)
    call = AIMessage(content="", id="call", tool_calls=[{"name": "web", "args": {}, "id": "c1"}])
    big_result = ToolMessage(content="y" * 4800, tool_call_id="c1", id="res")
    history = [
        *filler,
        call,
        big_result,
        AIMessage("done", id="done"),
        HumanMessage("next", id="h"),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    folded = {result["messages"][0].id, *(r.id for r in result["messages"][1:])}
    assert "call" not in folded and "res" not in folded


async def test_without_a_known_window_the_whole_prefix_folds() -> None:
    model = _recording_model()
    model.profile = None
    mw = _middleware(
        model=model,
        trigger=("messages", 4),
        keep=("messages", 1),
        archive=None,
        token_counter=_approx,
    )

    result = await mw.afold({"messages": _sized(13, 400)}, _config())

    assert result is not None
    assert len(result["messages"]) == 11


async def test_when_nothing_past_the_old_summary_fits_history_stays_and_says_why() -> None:
    log.reset()
    model = _recording_model(WINDOW)
    mw = _middleware(
        model=model,
        trigger=("messages", 3),
        keep=("messages", 1),
        archive=None,
        token_counter=_approx,
    )
    previous = HumanMessage(
        content="Here is a summary of the conversation to date:\n\nearlier work",
        additional_kwargs={"lc_source": "summarization"},
        id="summary",
    )
    history: list[AnyMessage] = [
        previous,
        HumanMessage("z" * 6000, id="huge"),
        HumanMessage("next", id="h"),
        AIMessage("on it", id="a"),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is None
    assert model.prompts == []
    [error] = [
        e for e in log.get()["errors"] if e["msg"].endswith("Summary input over the model's budget")
    ]
    assert error["message_count"] == 2
    assert error["budget_tokens"] > 0


def _chars(messages: Any) -> int:
    """Count one token per character, so a budget can be hit exactly."""
    return sum(len(str(m.content)) for m in messages)


def _window_for(budget: int) -> int:
    """Return the smallest window whose summary budget is exactly the given budget."""
    fraction = SUMMARY_INPUT_BUDGET_FRACTION
    window = int(budget / fraction)
    while int(window * fraction) < budget:
        window += 1
    assert int(window * fraction) == budget
    return window


@pytest.mark.parametrize(("fits", "folded"), [(0, 3), (-1, 2)], ids=["exactly_full", "one_over"])
async def test_the_budget_covers_the_whole_request_and_a_full_budget_still_fits(
    fits: int, folded: int
) -> None:
    """The leading prompt and the ask are sent too, so they count; exactly full is not over."""
    prompt = SystemMessage("static rules", id="static")
    history: list[AnyMessage] = [HumanMessage(content="a" * 40, id=f"m{i}") for i in range(6)]
    fixed = len("static rules") + len(CONVERSATION_SUMMARY_PROMPT)
    model = _recording_model(_window_for(fixed + 3 * 40 + fits))
    mw = _middleware(
        model=model,
        trigger=("messages", 4),
        keep=("messages", 1),
        archive=None,
        token_counter=_chars,
    )

    result = await mw.afold({"messages": [prompt, *history]}, _config())

    assert result is not None
    assert 1 + len(result["messages"][1:]) == folded


async def test_a_failed_fold_of_a_running_turn_counts_its_steps_too() -> None:
    log.reset()
    previous = HumanMessage(
        content="Here is a summary of the conversation to date:\n\nearlier work",
        additional_kwargs={"lc_source": "summarization"},
        id="summary",
    )
    mw = _middleware(
        model=_raising_model(), trigger=("messages", 4), keep=("messages", 2), archive=None
    )
    history: list[AnyMessage] = [
        previous,
        HumanMessage("the task", id="task"),
        *_tool_step(1),
        *_tool_step(2),
        *_tool_step(3),
    ]

    assert await mw.afold({"messages": history}, _config()) is None

    [failure] = [e for e in log.get()["errors"] if e["msg"].endswith("Summary generation failed")]
    # The old summary, the request and the two finished tool steps (a call and a result each).
    assert failure["message_count"] == 6


def test_with_no_running_request_everything_before_the_cut_folds() -> None:
    conversation: list[AnyMessage] = [
        AIMessage("an unprompted note", id="a0"),
        AIMessage("another", id="a1"),
        AIMessage("latest", id="a2"),
    ]

    assert summarization_module._foldable(conversation, 2) == conversation[:2]


async def test_a_fold_that_would_free_less_than_it_keeps_waits_for_more() -> None:
    """Regression: one large result held the kept tail, so every next call folded the little before it."""
    model = _recording_model(ROOMY_WINDOW)
    mw = _middleware(
        model=model,
        trigger=("tokens", 1_000),
        keep=("tokens", 300),
        archive=None,
        token_counter=_approx_tokens,
    )
    history: list[AnyMessage] = [
        HumanMessage("the task", id="task"),
        *_tool_step(1),
        *_integration_result(100),
    ]
    assert mw.should_fold({"messages": history})

    assert await mw.afold({"messages": history}, _config()) is None

    # Newer steps outgrow the kept tail, and the large result folds with its call at once.
    newer = [AIMessage("n" * 1_300, id="newer")]
    result = await mw.afold({"messages": [*history, *newer]}, _config())

    assert result is not None
    removed = {result["messages"][0].id, *(r.id for r in result["messages"][1:])}
    assert removed == {"call1", "res1"}
    assert len(model.threads) == 1


@pytest.mark.parametrize(("old_steps", "folds"), [(2, True), (1, False)])
async def test_a_fold_goes_ahead_once_it_frees_what_it_keeps(old_steps: int, folds: bool) -> None:
    mw = _middleware(trigger=("tokens", 1), keep=("tokens", 2), archive=None)

    result = await mw.afold({"messages": _replies(old_steps + 2)}, _config())

    assert (result is not None) is folds


def _thought(reasoning_tokens: int | None, blob_chars: int = 40_000) -> AIMessage:
    """Build a reply that thought, as OpenAI's Responses API returns it with storage off."""
    details = {} if reasoning_tokens is None else {"reasoning": reasoning_tokens}
    return AIMessage(
        content=[
            {"type": "reasoning", "summary": [], "encrypted_content": "e" * blob_chars},
            {"type": "text", "text": "x" * 400},
        ],
        id="thought",
        usage_metadata={
            "input_tokens": 60_000,
            "output_tokens": 2_100,
            "total_tokens": 62_100,
            "output_token_details": OutputTokenDetails(**details),
        },
    )


@pytest.mark.regression
def test_a_thought_counts_as_the_tokens_it_was_billed_not_as_its_encrypted_text() -> None:
    """Regression: 92 reasoning tokens counted as 1,278, so runs folded history far under the trigger."""
    mw = WorkspaceArchivingSummarizationMiddleware(
        model=_model(), trigger=("tokens", 5_000), keep=("tokens", 1_000)
    )

    counted = mw.token_counter([_thought(2_000)])

    assert 2_100 <= counted <= 2_120
    assert mw.should_fold({"messages": [_thought(2_000)]}) is False
    assert mw.should_fold({"messages": [_thought(5_000)]}) is True


@pytest.mark.parametrize(
    "message",
    [
        pytest.param(_thought(None), id="a thought with no reported count"),
        pytest.param(
            _thought(None).model_copy(
                update={
                    "usage_metadata": {"input_tokens": 9, "output_tokens": 9, "total_tokens": 18}
                }
            ),
            id="a thought with no breakdown of its output",
        ),
        pytest.param(
            _thought(None).model_copy(update={"usage_metadata": None}),
            id="a thought with no usage at all",
        ),
        pytest.param(AIMessage([{"type": "text", "text": "plain words"}]), id="blocks, no thought"),
        pytest.param(HumanMessage([{"type": "text", "text": "a question"}]), id="a user's blocks"),
        pytest.param(AIMessage("plain words"), id="plain text"),
    ],
)
def test_a_message_without_a_billed_thought_counts_as_langchain_counts_it(
    message: AnyMessage,
) -> None:
    mw = WorkspaceArchivingSummarizationMiddleware(
        model=_model(), trigger=("tokens", 5_000), keep=("tokens", 1_000)
    )

    assert mw.token_counter([message]) == count_tokens_approximately([message])


async def test_a_folded_turn_s_recall_and_clock_fold_with_it() -> None:
    # Each turn's recall block and clock stay in the thread with that turn. Folding
    # the turn removes them too, and the ask keeps them out of the record, where a
    # stale fact restated would read as current.
    model = _recording_model(ROOMY_WINDOW)
    mw = WorkspaceArchivingSummarizationMiddleware(
        model=model, trigger=("messages", 4), keep=("messages", 1), archive=None
    )
    recall = {"memory_recall": True}
    clock = {"time_context": True}
    state: AgentState[object] = {
        "messages": [
            SystemMessage("static prompt", id="s"),
            SystemMessage("recall 1", additional_kwargs=recall, id="r1"),
            HumanMessage("question 1", id="h1"),
            HumanMessage("clock 1", additional_kwargs=clock, id="t1"),
            AIMessage("answer 1", id="a1"),
            SystemMessage("recall 2", additional_kwargs=recall, id="r2"),
            HumanMessage("question 2", id="h2"),
            HumanMessage("clock 2", additional_kwargs=clock, id="t2"),
            AIMessage("answer 2", id="a2"),
            SystemMessage("recall 3", additional_kwargs=recall, id="r3"),
            HumanMessage("question 3", id="h3"),
            HumanMessage("clock 3", additional_kwargs=clock, id="t3"),
        ]
    }

    result = await mw.afold(state, _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "r1"
    assert {r.id for r in removals} == {"h1", "t1", "a1", "r2", "h2", "t2"}
    [ask] = model.prompts
    assert "the clock, the app the user is on, recalled memories" in ask
    assert _kept_openings(ask) == ""


@pytest.mark.regression
async def test_a_run_keeps_the_clock_its_request_was_sent_with() -> None:
    """Regression: a run's first fold took its clock, so the model no longer knew what day it was."""
    mw = _middleware(trigger=("messages", 4), keep=("messages", 2), archive=None)
    history: list[AnyMessage] = [
        HumanMessage("the task", id="task"),
        HumanMessage("[clock]", additional_kwargs={"time_context": True}, id="clock"),
        *_tool_step(1),
        *_tool_step(2),
        *_tool_step(3),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "call1"
    assert {r.id for r in removals} == {"res1", "call2", "res2"}


async def test_a_run_that_opens_the_thread_keeps_its_request_when_the_clock_ends_it() -> None:
    # The opening walk must stop at the thread's start: wrapping to the last message
    # (this turn's clock, a note) would fold the running request away.
    mw = _middleware(trigger=("messages", 4), keep=("messages", 2), archive=None)
    history: list[AnyMessage] = [
        HumanMessage("the task", id="task"),
        *_tool_step(1),
        *_tool_step(2),
        *_tool_step(3),
        HumanMessage("[clock]", additional_kwargs={"time_context": True}, id="clock"),
    ]

    result = await mw.afold({"messages": history}, _config())

    assert result is not None
    summary, *removals = result["messages"]
    assert summary.id == "call1"
    assert "task" not in {r.id for r in removals}


async def test_a_fold_keeps_the_work_it_folds_away_and_restates_the_work_list() -> None:
    """The run's results and plan must outlive the turns a fold removes."""
    mw = _RecordingMiddleware(
        parent_result=_summary_result(),
        model=_model(),
        trigger=("messages", 4),
        keep=("messages", 2),
        token_counter=_one_token_per_message,
        archive=None,
    )
    call: ToolCall = {"name": "fetch_thread", "args": {"id": "t1"}, "id": "c1", "type": "tool_call"}
    todos = [Todo(id="x1", content="reply to Ana", status="pending", created_at="")]
    kept = WorkRecord(request_id="request", call=call, result="an earlier fold's read")
    state = {
        "messages": [
            HumanMessage(content="triage my inbox", id="request"),
            AIMessage(content="", tool_calls=[call], id="a1"),
            ToolMessage(
                content="thread t1: Ana asks", tool_call_id="c1", name="fetch_thread", id="r1"
            ),
            *(AIMessage(content=f"note {i}", id=f"n{i}") for i in range(6)),
        ],
        "todos": todos,
        "work_log": [kept],
    }
    with _graph_config(user_id="u1", thread_id="c1"):
        update = await mw.abefore_model(cast("AgentState[object]", state), _runtime())

    assert update is not None
    assert update["work_log"] == [
        kept,
        WorkRecord(request_id="request", call=call, result="thread t1: Ana asks"),
    ]
    summary = update["messages"][0]
    assert isinstance(summary, HumanMessage)
    content = str(summary.content)
    # The work list follows the summary; it never replaces it.
    assert content.startswith("Here is a summary of the conversation to date:")
    assert content.endswith(f"\n\n{format_work_list(todos)}")


# --- a worker's fold counts only the history it can remove -------------------- #

#: Prod's fixed request prefix: system prompt, dynamic context and tool schemas (~47K).
_PREFIX_TOKENS = 47_000
#: One tool step's output, in tokens.
_STEP_TOKENS = 2_000


def _worker_summarizer() -> WorkspaceArchivingSummarizationMiddleware:
    """Return the summarizer the real worker stack builds, on a fake model with a 272K window."""
    model = GenericFakeChatModel(
        messages=iter([AIMessage(content="SUMMARY") for _ in range(10)]),
        profile={"max_input_tokens": 272_000},
    )
    return next(
        mw
        for mw in create_subagent_middleware(chat_llm=model)
        if isinstance(mw, WorkspaceArchivingSummarizationMiddleware)
    )


def _history_tokens(messages: list[AnyMessage]) -> int:
    """Tokens after the fixed prefix and the brief: what a fold can remove."""
    return count_tokens_approximately(messages[2:])


def _reported_step(n: int, request_tokens: int, provider: object) -> list[AnyMessage]:
    # The provider reports the whole request, prefix and tool schemas included, as prod's does.
    call = AIMessage(
        content="",
        id=f"call{n}",
        tool_calls=[{"name": "web", "args": {}, "id": f"c{n}"}],
        usage_metadata={
            "input_tokens": request_tokens,
            "output_tokens": 50,
            "total_tokens": request_tokens + 50,
        },
        response_metadata={"model_provider": provider},
    )
    result = ToolMessage(content="r" * (4 * _STEP_TOKENS), tool_call_id=f"c{n}", id=f"res{n}")
    return [call, result]


def _applied(messages: list[AnyMessage], update: SummaryUpdate) -> list[AnyMessage]:
    """Apply a fold as the checkpoint does: the summary takes its id's place, tombstones go."""
    summary, *tombstones = update["messages"]
    assert isinstance(summary, HumanMessage)
    removed = {t.id for t in tombstones}
    return [summary if m.id == summary.id else m for m in messages if m.id not in removed]


@pytest.mark.regression
async def test_a_worker_with_a_large_fixed_prefix_folds_once_at_the_history_trigger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: the trigger counted the ~47K prefix, so a run refolded on every call after its first."""

    async def stored(**_kwargs: object) -> tuple[None, str]:
        return None, "/workspace/archives/a.json"

    monkeypatch.setattr(summarization_module, "write_session_file", stored)
    mw = _worker_summarizer()
    provider = mw.model._get_ls_params().get("ls_provider")
    messages: list[AnyMessage] = [
        SystemMessage(content="p" * (4 * _PREFIX_TOKENS), id="prompt"),
        HumanMessage("Fetch every record.", id="brief"),
    ]
    folds: list[int] = []
    history_at_call: list[int] = []

    for call in range(40):
        history_at_call.append(_history_tokens(messages))
        update = await mw.afold({"messages": messages}, _config(user_id="u", thread_id="t"))
        if update is not None:
            folds.append(call)
            messages = _applied(messages, update)
        if folds and call > folds[0] + 2:
            break
        request = count_tokens_approximately(messages)
        messages = [*messages, *_reported_step(call, request, provider)]

    # The worker stack's own bounds, so the test runs against any version of them.
    (_, trigger), (_, keep) = (
        ContextOptions().summarization_trigger,
        ContextOptions().summarization_keep,
    )
    first = folds[0]
    assert history_at_call[first] >= trigger
    assert history_at_call[first - 1] < trigger
    assert folds == [first], "the run folded again on the calls right after its fold"
    assert _history_tokens(messages) <= keep + 4 * _STEP_TOKENS
