"""Unit tests for CommsContinuityMiddleware deep multi-turn reasoning elevation."""

from __future__ import annotations

from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
import pytest

from app.agents.context.slots import PRESENCE_NOTE_MARKER, TIME_CONTEXT_MARKER
from app.agents.llm.lane import ModelLane
from app.agents.middleware.comms_continuity import (
    COMMS_CONTINUITY_MIN_USER_TURNS,
    COMMS_CONTINUITY_NOTE,
    CommsContinuityMiddleware,
    ContinuityMode,
    continuity_eligibility,
    count_user_turns,
)
from app.constants.chat import ConversationSource
from app.constants.llm import (
    AGENT_REASONING,
    COMMS_MODEL_NAME,
    LANE_FIELD_ID,
    OPENAI_VISION_MODEL_NAME,
    LLMProviderName,
)
from app.models.agent_models import AgentConfigurable
from app.services.conversation.comms_input import SYSTEM_EVENT_NOTE_MARKER

pytestmark = pytest.mark.unit


def _comms_lane(*, reasoning: dict[str, str] | None = None) -> dict[str, object]:
    lane = ModelLane(
        provider=LLMProviderName.OPENAI,
        model=COMMS_MODEL_NAME,
        reasoning=cast("Any", reasoning),
        provider_pin=None,
    )
    return cast("dict[str, object]", lane.to_configurable())


def _base_configurable(**overrides: object) -> AgentConfigurable:
    cfg: dict[str, object] = {
        LANE_FIELD_ID: _comms_lane(),
        "conversation_source": ConversationSource.WEB.value,
        "conversation_step": {"asked": True},
        "session_id": "sess-123",
    }
    cfg.update(overrides)
    return cast("AgentConfigurable", cfg)


def _thread(user_turns: int) -> list[AnyMessage]:
    msgs: list[AnyMessage] = [SystemMessage(content="system prompt")]
    for idx in range(1, user_turns + 1):
        msgs.append(HumanMessage(content=f"[#{idx}] User turn {idx}"))
        if idx < user_turns:
            msgs.append(AIMessage(content=f"Assistant reply {idx}"))
    return msgs


def test_count_user_turns_ignores_time_presence_and_system_notes() -> None:
    msgs: list[AnyMessage] = [
        HumanMessage(content="[#1] Hello"),
        HumanMessage(content="Current time: 10:00", additional_kwargs={TIME_CONTEXT_MARKER: True}),
        HumanMessage(content="User active", additional_kwargs={PRESENCE_NOTE_MARKER: True}),
        HumanMessage(
            content="[Background work finished.]",
            additional_kwargs={SYSTEM_EVENT_NOTE_MARKER: True},
        ),
        HumanMessage(content="   "),
        HumanMessage(content="[#2] Follow-up"),
    ]
    assert count_user_turns(msgs) == 2


@pytest.mark.parametrize("turns", [1, 2, 3])
def test_everyday_short_chats_below_threshold_stay_on_default_lane(turns: int) -> None:
    decision = continuity_eligibility(_thread(turns), _base_configurable())
    assert decision.eligible is False
    assert decision.reason == "below_turn_threshold"
    assert decision.user_turns == turns


def _tool_thread(latest_user_text: str) -> list[AnyMessage]:
    return [
        SystemMessage(content="system prompt"),
        HumanMessage(content="[#1] Add oat milk to my todos"),
        AIMessage(
            content="",
            tool_calls=[{"name": "create_todo", "args": {"title": "oat milk"}, "id": "tc1"}],
        ),
        ToolMessage(content='{"ok": true}', tool_call_id="tc1", name="create_todo"),
        AIMessage(content="Added oat milk."),
        HumanMessage(content="[#2] List my todos"),
        AIMessage(
            content="",
            tool_calls=[{"name": "list_todos", "args": {}, "id": "tc2"}],
        ),
        ToolMessage(content='{"todos": ["oat milk"]}', tool_call_id="tc2", name="list_todos"),
        AIMessage(content="You have oat milk."),
        HumanMessage(content="[#3] Add eggs to my todos"),
        AIMessage(
            content="",
            tool_calls=[{"name": "create_todo", "args": {"title": "eggs"}, "id": "tc3"}],
        ),
        ToolMessage(content='{"ok": true}', tool_call_id="tc3", name="create_todo"),
        AIMessage(content="Added eggs."),
        HumanMessage(content=f"[#4] {latest_user_text}"),
    ]


def test_deep_multi_turn_web_chat_is_eligible() -> None:
    decision = continuity_eligibility(
        _thread(COMMS_CONTINUITY_MIN_USER_TURNS), _base_configurable()
    )
    assert decision.eligible is True
    assert decision.mode is ContinuityMode.REASONING_MEDIUM
    assert decision.reason == "eligible"
    assert decision.user_turns == COMMS_CONTINUITY_MIN_USER_TURNS
    assert decision.lane is not None
    assert decision.lane.model == COMMS_MODEL_NAME


def test_control_only_tool_history_still_elevates_to_reasoning_medium() -> None:
    msgs: list[AnyMessage] = [
        SystemMessage(content="system prompt"),
        HumanMessage(content="[#1] Hello"),
        AIMessage(
            content="",
            tool_calls=[{"name": "answered", "args": {"id": 1}, "id": "c1"}],
        ),
        ToolMessage(content="ok", tool_call_id="c1", name="answered"),
        AIMessage(content="Hi there."),
        HumanMessage(content="[#2] Tell me about coffee"),
        AIMessage(content="Coffee is brewed from roasted beans."),
        HumanMessage(content="[#3] What about tea"),
        AIMessage(content="Tea is steeped from leaves."),
        HumanMessage(content="[#4] Which fits my morning routine?"),
    ]
    decision = continuity_eligibility(msgs, _base_configurable())
    assert decision.eligible is True
    assert decision.mode is ContinuityMode.REASONING_MEDIUM


def test_crud_tool_thread_without_edit_or_revert_cue_uses_note_only() -> None:
    decision = continuity_eligibility(_tool_thread("Mark oat milk as done"), _base_configurable())
    assert decision.eligible is True
    assert decision.mode is ContinuityMode.NOTE_ONLY
    assert decision.reason == "tool_thread_note_only"
    assert decision.user_turns == 4


@pytest.mark.parametrize(
    "prompt",
    [
        "Revert to turn 2",
        "Rewrite the earlier draft in 120 words",
        "Convert markdown to plain text emphasis in ALL CAPS",
        "Use the earlier version from before",
        "Move the afternoon meeting on the schedule to 4pm",
    ],
)
def test_tool_thread_with_edit_or_revert_cue_elevates_to_reasoning_medium(prompt: str) -> None:
    decision = continuity_eligibility(_tool_thread(prompt), _base_configurable())
    assert decision.eligible is True
    assert decision.mode is ContinuityMode.REASONING_MEDIUM
    assert decision.reason == "eligible"


@pytest.mark.parametrize(
    ("overrides", "expected_reason"),
    [
        ({"conversation_source": ConversationSource.VOICE.value}, "voice_channel"),
        ({"conversation_step": {"asked": False}}, "not_user_asked"),
        ({"winding_down": True}, "winding_down"),
        ({"reports_automation": True}, "reports_automation"),
        ({"connected_app_grant_id": "grant-1"}, "connected_app"),
        (
            {
                LANE_FIELD_ID: ModelLane(
                    provider=LLMProviderName.OPENAI,
                    model=OPENAI_VISION_MODEL_NAME,
                    reasoning=None,
                    provider_pin=None,
                ).to_configurable()
            },
            "ineligible_lane",
        ),
        (
            {
                LANE_FIELD_ID: ModelLane(
                    provider=LLMProviderName.OPENAI,
                    model=COMMS_MODEL_NAME,
                    reasoning={"effort": "medium"},
                    provider_pin=None,
                ).to_configurable()
            },
            "ineligible_lane",
        ),
    ],
)
def test_ineligible_contexts_fail_closed(
    overrides: dict[str, object], expected_reason: str
) -> None:
    decision = continuity_eligibility(_thread(6), _base_configurable(**overrides))
    assert decision.eligible is False
    assert decision.reason == expected_reason


async def test_awrap_model_call_passes_through_for_short_threads() -> None:
    fake_llm = MagicMock()
    mw = CommsContinuityMiddleware(chat_llm=fake_llm)
    expected = ModelResponse(result=[AIMessage(content="quick reply")])
    handler = AsyncMock(return_value=expected)
    req = MagicMock(spec=ModelRequest)
    req.messages = _thread(2)
    req.system_message = None
    req.tools = []
    cfg: RunnableConfig = {"configurable": dict(_base_configurable())}

    with patch("app.agents.middleware.comms_continuity.current_run_config", return_value=cfg):
        result = await mw.awrap_model_call(req, handler)

    assert result is expected
    handler.assert_awaited_once_with(req)
    fake_llm.with_config.assert_not_called()


async def test_awrap_model_call_elevates_deep_thread_to_low_reasoning_with_tools() -> None:
    @tool
    def dummy_lookup(query: str) -> str:
        """Return the query unchanged."""
        return query

    bound_model = MagicMock()
    bound_with_tools = MagicMock()
    bound_model.bind_tools.return_value = bound_with_tools
    fake_llm = MagicMock()
    fake_llm.with_config.return_value = bound_model

    mw = CommsContinuityMiddleware(chat_llm=fake_llm)
    handler = AsyncMock()
    req = MagicMock(spec=ModelRequest)
    req.messages = _thread(5)
    req.system_message = SystemMessage(content="sys")
    req.tools = [dummy_lookup]
    cfg: RunnableConfig = {"configurable": dict(_base_configurable())}
    elevated_reply = AIMessage(content="careful multi-turn reply")

    with (
        patch("app.agents.middleware.comms_continuity.current_run_config", return_value=cfg),
        patch(
            "app.agents.middleware.comms_continuity.bind_sticky_session",
            return_value=bound_with_tools,
        ) as mock_sticky,
        patch(
            "app.agents.middleware.comms_continuity.ainvoke_llm",
            new=AsyncMock(return_value=elevated_reply),
        ) as mock_invoke,
    ):
        result = await mw.awrap_model_call(req, handler)

    handler.assert_not_awaited()
    assert result.result == [elevated_reply]
    bound_model.bind_tools.assert_called_once_with([dummy_lookup])
    mock_sticky.assert_called_once_with(bound_with_tools, "sess-123-comms_agent")
    assert mock_invoke.await_args is not None
    invoke_args = mock_invoke.await_args.args
    invoke_kwargs = mock_invoke.await_args.kwargs
    sent_messages = invoke_args[1]
    assert sent_messages[-2] == SystemMessage(content=COMMS_CONTINUITY_NOTE)
    assert sent_messages[-1] == req.messages[-1]
    sent_cfg = invoke_kwargs["config"]["configurable"]
    assert sent_cfg["model"] == COMMS_MODEL_NAME
    assert sent_cfg["reasoning"] == AGENT_REASONING
    assert sent_cfg[LANE_FIELD_ID]["model"] == COMMS_MODEL_NAME
    assert sent_cfg[LANE_FIELD_ID]["reasoning"] == AGENT_REASONING
    assert invoke_kwargs["options"].meter_auxiliary is False
    assert invoke_kwargs["options"].sticky_session_id == "sess-123-comms_agent"


async def test_awrap_model_call_preserves_tool_placements_on_reasoning_medium() -> None:
    @tool
    def dummy_lookup(query: str) -> str:
        """Return the query unchanged."""
        return query

    bound_model = MagicMock()
    bound_with_tools = MagicMock()
    bound_with_placements = MagicMock()
    bound_model.bind_tools.return_value = bound_with_tools
    fake_llm = MagicMock()
    fake_llm.with_config.return_value = bound_model

    mw = CommsContinuityMiddleware(chat_llm=fake_llm)
    handler = AsyncMock()
    placements = {"create_todo": "msg-2", "list_todos": "msg-4"}
    req = MagicMock(spec=ModelRequest)
    req.messages = _tool_thread("Revert to turn 2 and keep it under 50 words")
    req.system_message = SystemMessage(content="sys")
    req.tools = [dummy_lookup]
    req.state = {"tool_placements": placements}
    cfg: RunnableConfig = {"configurable": dict(_base_configurable())}
    elevated_reply = AIMessage(content="reverted reply")
    fallback_lane = ModelLane(
        provider=LLMProviderName.OPENROUTER,
        model=COMMS_MODEL_NAME,
        reasoning=AGENT_REASONING,
        provider_pin=None,
    )

    with (
        patch("app.agents.middleware.comms_continuity.current_run_config", return_value=cfg),
        patch.object(ModelLane, "fallback", return_value=fallback_lane),
        patch(
            "app.agents.middleware.comms_continuity.bind_tool_placements",
            return_value=bound_with_placements,
        ) as mock_placements,
        patch(
            "app.agents.middleware.comms_continuity.bind_sticky_session",
            return_value=bound_with_placements,
        ) as mock_sticky,
        patch(
            "app.agents.middleware.comms_continuity.ainvoke_llm",
            new=AsyncMock(return_value=elevated_reply),
        ) as mock_invoke,
    ):
        result = await mw.awrap_model_call(req, handler)
        assert mock_invoke.await_args is not None
        fallback_factory = mock_invoke.await_args.kwargs["fallback"]
        assert fallback_factory is not None
        fallback_factory()

    handler.assert_not_awaited()
    assert result.result == [elevated_reply]
    assert bound_model.bind_tools.call_count == 2
    assert mock_placements.call_count == 2
    mock_placements.assert_called_with(bound_with_tools, placements)
    assert mock_sticky.call_count == 2
    mock_sticky.assert_called_with(bound_with_placements, "sess-123-comms_agent")
    assert mock_invoke.await_args is not None
    sent_messages = mock_invoke.await_args.args[1]
    assert sent_messages[-2] == SystemMessage(content=COMMS_CONTINUITY_NOTE)
    assert sent_messages[-1] == req.messages[-1]


async def test_awrap_model_call_uses_note_only_via_handler_for_crud_tool_threads() -> None:
    fake_llm = MagicMock()
    mw = CommsContinuityMiddleware(chat_llm=fake_llm)
    expected = ModelResponse(result=[AIMessage(content="Marked oat milk done.")])
    handler = AsyncMock(return_value=expected)
    overridden_req = MagicMock(spec=ModelRequest)
    req = MagicMock(spec=ModelRequest)
    req.messages = _tool_thread("Mark oat milk as done")
    req.system_message = SystemMessage(content="sys")
    req.tools = []
    req.state = {"tool_placements": {"create_todo": "msg-2"}}
    req.override.return_value = overridden_req
    cfg: RunnableConfig = {"configurable": dict(_base_configurable())}

    with patch("app.agents.middleware.comms_continuity.current_run_config", return_value=cfg):
        result = await mw.awrap_model_call(req, handler)

    assert result is expected
    fake_llm.with_config.assert_not_called()
    req.override.assert_called_once()
    overridden_messages = req.override.call_args.kwargs["messages"]
    assert overridden_messages[-2] == SystemMessage(content=COMMS_CONTINUITY_NOTE)
    assert overridden_messages[-1] == req.messages[-1]
    handler.assert_awaited_once_with(overridden_req)


def test_continuity_note_respects_prompt_hygiene() -> None:
    assert "—" not in COMMS_CONTINUITY_NOTE
    assert "–" not in COMMS_CONTINUITY_NOTE
    assert "here's the thing" not in COMMS_CONTINUITY_NOTE.lower()


async def test_build_comms_graph_registers_continuity_after_retry_and_narrator() -> None:
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langgraph.store.memory import InMemoryStore

    from app.agents.core.graph_builder import build_graph as bg
    from app.agents.middleware.comms_narrator import CommsNarratorMiddleware
    from app.agents.middleware.empty_completion import EmptyCompletionRetryMiddleware

    fake_llm = GenericFakeChatModel(messages=iter([AIMessage(content="ok")]))
    fake_llm.profile = {"max_input_tokens": 100_000}
    captured_agent_config: list[Any] = []

    def spy_create_agent(*args: Any, **kwargs: Any) -> MagicMock:
        captured_agent_config.append(kwargs["agent_config"])
        builder = MagicMock()
        builder.compile.return_value = MagicMock()
        return builder

    with (
        patch.object(bg, "get_tool_registry", AsyncMock(return_value=MagicMock())),
        patch.object(bg, "comms_tool_dict", return_value={}),
        patch.object(bg, "get_catalog_store", AsyncMock(return_value=InMemoryStore())),
        patch.object(bg, "get_checkpointer_manager", AsyncMock(return_value=None)),
        patch.object(bg, "create_agent", side_effect=spy_create_agent),
    ):
        async with bg.build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True):
            pass

    stack = captured_agent_config[0].middleware
    assert isinstance(stack[-3], EmptyCompletionRetryMiddleware)
    assert isinstance(stack[-2], CommsNarratorMiddleware)
    assert isinstance(stack[-1], CommsContinuityMiddleware)


async def test_acall_model_and_to_agent_state_forward_tool_placements_to_continuity_middleware() -> (
    None
):
    """End-to-end boundary test: acall_model -> wrap_model_invocation -> to_agent_state -> middleware."""
    from langgraph.store.memory import InMemoryStore

    from app.agents.middleware.runtime_adapter import to_agent_state
    from app.override.langgraph_bigtool.create_agent import (
        AgentConfig,
        ToolRetrievalConfig,
        create_agent,
    )

    @tool
    def earlier_loaded_tool(query: str) -> str:
        """Look up earlier data."""
        return query

    @tool
    def newly_loaded_tool(query: str) -> str:
        """Look up fresh data."""
        return query

    messages: list[AnyMessage] = [
        SystemMessage(content="static system", id="sys-1"),
        HumanMessage(content="[#1] Check oat milk", id="h-1"),
        AIMessage(
            content="",
            id="a-1",
            tool_calls=[{"name": "earlier_loaded_tool", "args": {"query": "oat"}, "id": "tc-1"}],
        ),
        ToolMessage(content="ok", tool_call_id="tc-1", name="earlier_loaded_tool", id="tm-1"),
        AIMessage(content="Checked.", id="a-2"),
        HumanMessage(content="[#2] Check eggs", id="h-2"),
        AIMessage(content="Checked eggs.", id="a-3"),
        HumanMessage(content="[#3] Check bread", id="h-3"),
        AIMessage(content="Checked bread.", id="a-4"),
        HumanMessage(content="[#4] Revert to turn 1 and keep it under 40 words", id="h-4"),
    ]

    # Direct unit verification of to_agent_state forwarding.
    converted = to_agent_state(
        {
            "messages": messages,
            "selected_tool_ids": ["earlier_loaded_tool", "newly_loaded_tool"],
            "tool_placements": {"earlier_loaded_tool": "tm-1"},
        }
    )
    assert converted["tool_placements"] == {"earlier_loaded_tool": "tm-1"}

    bound_model = MagicMock()
    bound_with_tools = MagicMock()
    bound_with_placements = MagicMock()
    bound_model.bind_tools.return_value = bound_with_tools
    fake_llm = MagicMock()
    fake_llm.with_config.return_value = bound_model

    mw = CommsContinuityMiddleware(chat_llm=fake_llm)
    graph = create_agent(
        fake_llm,
        {
            "earlier_loaded_tool": earlier_loaded_tool,
            "newly_loaded_tool": newly_loaded_tool,
        },
        tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
        agent_config=AgentConfig(middleware=[mw]),
    ).compile(store=InMemoryStore())

    cfg: RunnableConfig = {"configurable": dict(_base_configurable())}
    elevated_reply = AIMessage(content="Reverted to turn 1.")

    with (
        patch("app.agents.middleware.comms_continuity.current_run_config", return_value=cfg),
        patch(
            "app.agents.middleware.comms_continuity.bind_tool_placements",
            return_value=bound_with_placements,
        ) as mock_placements,
        patch(
            "app.agents.middleware.comms_continuity.bind_sticky_session",
            return_value=bound_with_placements,
        ),
        patch(
            "app.agents.middleware.comms_continuity.ainvoke_llm",
            new=AsyncMock(return_value=elevated_reply),
        ),
    ):
        result = await graph.ainvoke(
            {
                "messages": messages,
                "selected_tool_ids": ["earlier_loaded_tool", "newly_loaded_tool"],
                "tool_placements": {"earlier_loaded_tool": "tm-1"},
            },
            config=cfg,
        )

    assert result["messages"][-1] == elevated_reply
    mock_placements.assert_called_once_with(
        bound_with_tools,
        {"earlier_loaded_tool": "tm-1", "newly_loaded_tool": "h-4"},
    )
