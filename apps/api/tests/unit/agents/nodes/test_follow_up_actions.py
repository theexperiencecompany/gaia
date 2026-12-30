import asyncio
from collections.abc import Iterator
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.utils.function_calling import convert_to_openai_tool
from prometheus_client import REGISTRY
import pytest
import tiktoken

from app.agents.context.slots import PRESENCE_NOTE_MARKER, mark
from app.agents.core.nodes.follow_up_actions_node import (
    _FOLLOW_UP_CONTEXT_MAX_CHARS,
    _PREVIOUS_ACTIONS_MESSAGE_WINDOW,
    FollowUpActions,
    _delegated_to_executor,
    _pretty_print_messages,
    _skip_for_reply_shape,
    follow_up_actions_node,
    generate_follow_up_actions,
)
from app.constants.general import CALL_EXECUTOR_NAME
from app.constants.llm import ReasoningLevel
from app.constants.log_tags import LogTag
from app.models import integration_models
from app.override.langgraph_bigtool.utils import State
from app.templates.docstrings.follow_up_actions_tool_docs import (
    FOLLOW_UP_MIN_CACHE_TOKENS,
    SUGGEST_FOLLOW_UP_ACTIONS,
)
from tests.helpers import captured_wide_event, last_await


def _make_state(messages=None):
    return {"messages": messages or [], "selected_tool_ids": [], "todos": []}


def _make_config(user_id="user-123"):
    return {
        "configurable": {
            "user_id": user_id,
            "thread_id": "thread-abc",
            "conversation_id": "conv-abc",
        }
    }


def _make_store():
    return MagicMock()


@pytest.fixture(autouse=True)
def previous_actions_lookup() -> Iterator[AsyncMock]:
    """Stub the already-shown-suggestions read so no test reaches the database.

    Tests that care about dedup set its return value or side effect.
    """
    with patch(
        "app.agents.core.nodes.follow_up_actions_node.conversation_repository"
        ".get_recent_follow_up_actions",
        new=AsyncMock(return_value=[]),
    ) as lookup:
        yield lookup


class TestPrettyPrintMessages:
    def test_excludes_system_messages_by_default(self):
        messages: list[AnyMessage] = [
            SystemMessage(content="system prompt"),
            HumanMessage(content="hello"),
            AIMessage(content="hi there"),
        ]
        result = _pretty_print_messages(messages)
        assert "system prompt" not in result
        assert "hello" in result
        assert "hi there" in result

    def test_includes_system_messages_when_flag_false(self):
        messages: list[AnyMessage] = [SystemMessage(content="system prompt")]
        result = _pretty_print_messages(messages, ignore_system_messages=False)
        assert "system prompt" in result

    def test_empty_list_returns_empty_string(self):
        result = _pretty_print_messages([])
        assert result == ""

    def test_only_system_messages_returns_empty_by_default(self):
        messages: list[AnyMessage] = [SystemMessage(content="only system")]
        result = _pretty_print_messages(messages)
        assert result == ""

    def test_context_under_the_cap_is_returned_whole(self):
        messages: list[AnyMessage] = [HumanMessage(content="hello"), AIMessage(content="hi there")]
        expected = "".join(m.pretty_repr() for m in messages)
        assert len(expected) < _FOLLOW_UP_CONTEXT_MAX_CHARS

        assert _pretty_print_messages(messages) == expected

    def test_context_over_the_cap_keeps_exactly_the_newest_chars(self):
        # The cap trims the HEAD, never the tail: follow-ups react to the newest exchange.
        messages: list[AnyMessage] = [
            HumanMessage(content="A" * 4_000),
            AIMessage(content="B" * 4_000),
        ]
        full = "".join(m.pretty_repr() for m in messages)
        assert len(full) > _FOLLOW_UP_CONTEXT_MAX_CHARS

        result = _pretty_print_messages(messages)

        assert len(result) == _FOLLOW_UP_CONTEXT_MAX_CHARS
        assert result == full[-_FOLLOW_UP_CONTEXT_MAX_CHARS:]


class TestFollowUpActionsNode:
    @pytest.mark.asyncio
    async def test_stream_closed_on_first_write_returns_state_immediately(self):
        state = _make_state([HumanMessage(content="hi"), AIMessage(content="hello")])
        config = _make_config()
        store = _make_store()

        mock_writer = MagicMock(side_effect=RuntimeError("stream closed"))

        with patch(
            "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
            return_value=mock_writer,
        ):
            result = await follow_up_actions_node(state, config, store)

        assert result is state
        mock_writer.assert_called_once_with({"main_response_complete": True})

    @pytest.mark.asyncio
    async def test_insufficient_messages_writes_empty_actions(self):
        state = _make_state([HumanMessage(content="hi")])
        config = _make_config()
        store = _make_store()

        written_values = []
        mock_writer = MagicMock(side_effect=written_values.append)

        with patch(
            "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
            return_value=mock_writer,
        ):
            result = await follow_up_actions_node(state, config, store)

        assert result is state
        assert {"main_response_complete": True} in written_values
        assert {"follow_up_actions": []} in written_values

    @pytest.mark.asyncio
    async def test_empty_messages_writes_empty_actions(self):
        state = _make_state([])
        config = _make_config()
        store = _make_store()

        written_values = []
        mock_writer = MagicMock(side_effect=written_values.append)

        with patch(
            "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
            return_value=mock_writer,
        ):
            result = await follow_up_actions_node(state, config, store)

        assert result is state
        assert {"follow_up_actions": []} in written_values

    @pytest.mark.asyncio
    async def test_a_state_without_messages_writes_empty_actions(self):
        state = cast(State, {"selected_tool_ids": [], "todos": []})  # no messages channel at all
        written_values = []
        mock_writer = MagicMock(side_effect=written_values.append)

        with patch(
            "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
            return_value=mock_writer,
        ):
            result = await follow_up_actions_node(state, _make_config(), _make_store())

        assert result is state
        assert {"follow_up_actions": []} in written_values

    @pytest.mark.asyncio
    async def test_node_emits_latency_span(self):
        state = _make_state([HumanMessage(content="hi")])
        config: RunnableConfig = {
            "configurable": {
                "user_id": "user-123",
                "thread_id": "thread-abc",
                "agent_name": "node-test-agent",
            },
        }
        before = (
            REGISTRY.get_sample_value(
                "graph_node_seconds_count",
                {"node": "follow_up_actions", "agent": "node-test-agent"},
            )
            or 0.0
        )
        mock_writer = MagicMock(side_effect=lambda *a, **k: None)

        with patch(
            "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
            return_value=mock_writer,
        ):
            await follow_up_actions_node(state, config, _make_store())

        assert (
            REGISTRY.get_sample_value(
                "graph_node_seconds_count",
                {"node": "follow_up_actions", "agent": "node-test-agent"},
            )
            == before + 1
        )

    @pytest.mark.asyncio
    async def test_node_records_the_exact_elapsed_seconds(self):
        # Two pinned clock reads land exactly 0.25; a sign error (end + start) would
        # record 20.25, so this pins the direction of the subtraction, not just that
        # an observation happened.
        state = _make_state([HumanMessage(content="hi")])
        config: RunnableConfig = {
            "configurable": {
                "user_id": "user-123",
                "thread_id": "thread-abc",
                "agent_name": "span-test-agent",
            },
        }
        labels = {"node": "follow_up_actions", "agent": "span-test-agent"}
        before = REGISTRY.get_sample_value("graph_node_seconds_sum", labels) or 0.0
        mock_writer = MagicMock(side_effect=lambda *a, **k: None)

        with (
            patch(
                "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
                return_value=mock_writer,
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.time.perf_counter",
                side_effect=[10.0, 10.25],
            ),
        ):
            await follow_up_actions_node(state, config, _make_store())

        assert REGISTRY.get_sample_value("graph_node_seconds_sum", labels) == before + 0.25

    @pytest.mark.asyncio
    async def test_a_background_turn_suggests_nothing_and_calls_no_model(self) -> None:
        """Live: every silent brief voice turn paid for follow-ups no stream was there to show."""
        state = _make_state(
            [HumanMessage(content="Voice today's brief"), AIMessage(content='{"headline": "x"}')]
        )
        config = _make_config()
        config["configurable"]["execution_mode"] = "background"
        model = AsyncMock()
        writer = MagicMock()

        with (
            patch(
                "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
                return_value=writer,
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.get_user_integration_capabilities",
                new=AsyncMock(
                    return_value=integration_models.UserIntegrationCapabilities(tool_names=[])
                ),
            ),
            patch("app.agents.core.nodes.follow_up_actions_node.ainvoke_structured", new=model),
        ):
            result = await follow_up_actions_node(state, config, _make_store())

        assert result is state
        model.assert_not_awaited()
        writer.assert_not_called()

    @pytest.mark.parametrize(
        "turn",
        [
            {"reports_automation": True},
            {"conversation_source": "telegram"},
            {"conversation_source": "imessage"},
            {"conversation_source": "mcp"},
        ],
    )
    async def test_a_turn_with_nobody_to_tap_a_suggestion_calls_no_model(
        self, turn: dict[str, object]
    ) -> None:
        """Regression: todo reports and messaging apps, which show no chips, paid for them."""
        state = _make_state([HumanMessage(content="run"), AIMessage(content="Nothing new today.")])
        config = _make_config()
        config["configurable"].update(turn)
        model = AsyncMock()
        writer = MagicMock()

        with (
            patch(
                "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
                return_value=writer,
            ),
            # Everything past the skip works, so only the skip keeps the model from being asked.
            patch(
                "app.agents.core.nodes.follow_up_actions_node.get_user_integration_capabilities",
                new=AsyncMock(
                    return_value=integration_models.UserIntegrationCapabilities(tool_names=[])
                ),
            ),
            patch("app.agents.core.nodes.follow_up_actions_node.ainvoke_structured", new=model),
        ):
            result = await follow_up_actions_node(state, config, _make_store())

        assert result is state
        model.assert_not_awaited()
        # The reply still completes: its stream says so, and that there is nothing to suggest.
        completed, suggested = [write.args[0] for write in writer.call_args_list]
        assert completed == {"main_response_complete": True}
        assert suggested == {"follow_up_actions": []}

    @pytest.mark.asyncio
    async def test_happy_path_with_user_id_streams_actions(self):
        messages = [
            HumanMessage(content="Can you help me schedule a meeting?"),
            AIMessage(content="Sure, I've scheduled the meeting for tomorrow at 10am."),
        ]
        state = _make_state(messages)
        config = _make_config(user_id="user-123")
        store = _make_store()

        suggested_actions = ["Schedule another meeting", "Send invites", "Set reminder"]
        follow_up = FollowUpActions(actions=suggested_actions)

        written_values = []
        mock_writer = MagicMock(side_effect=written_values.append)

        captured_llm_inputs = []

        async def capture_invoke(_schema, msgs, *, label=None, config=None, options=None):
            captured_llm_inputs.append(msgs)
            return follow_up

        with (
            patch(
                "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
                return_value=mock_writer,
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.get_user_integration_capabilities",
                new=AsyncMock(
                    return_value=integration_models.UserIntegrationCapabilities(
                        tool_names=["GMAIL_FETCH_MESSAGES", "SLACK_POST_MESSAGE"] * 250,
                        capabilities={
                            "slack": integration_models.IntegrationCapability(
                                name="Slack", tools=[]
                            ),
                            "gmail": integration_models.IntegrationCapability(
                                name="Gmail", tools=[]
                            ),
                        },
                    )
                ),
            ) as capabilities,
            patch(
                "app.agents.core.nodes.follow_up_actions_node.ainvoke_structured",
                new=capture_invoke,
            ),
        ):
            result = await follow_up_actions_node(state, config, store)

        assert result is state
        capabilities.assert_awaited_once_with("user-123")
        assert {"main_response_complete": True} in written_values
        assert {"follow_up_actions": suggested_actions} in written_values

        # [static_system, dynamic_human]: display names live in the HumanMessage so the
        # static system prefix stays byte-identical across users and tool_choice="auto"
        # fires reliably on providers that return empty replies on [System, System].
        assert len(captured_llm_inputs) == 1
        msgs = captured_llm_inputs[0]
        assert len(msgs) == 2
        assert isinstance(msgs[0], SystemMessage)
        assert isinstance(msgs[1], HumanMessage)
        dynamic_context = msgs[1].content
        assert "Connected apps: Gmail, Slack\n" in dynamic_context
        assert "Core capabilities: " in dynamic_context
        assert "GMAIL_FETCH_MESSAGES" not in dynamic_context
        assert "SLACK_POST_MESSAGE" not in dynamic_context
        assert len(dynamic_context.split("\nContext: ", 1)[0]) < 220
        assert msgs[0].content == SUGGEST_FOLLOW_UP_ACTIONS

    @pytest.mark.asyncio
    async def test_happy_path_no_user_id_uses_core_capabilities_and_disables_reasoning(self):
        messages = [
            HumanMessage(content="What can you do?"),
            AIMessage(content="I can help with many tasks."),
        ]
        state = _make_state(messages)
        config = _make_config(user_id=None)
        config["configurable"].pop("user_id")
        store = _make_store()

        suggested_actions = ["Search the web", "Set a reminder"]
        llm = AsyncMock(return_value=FollowUpActions(actions=suggested_actions))

        with (
            patch(
                "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
                return_value=MagicMock(side_effect=[].append),
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.ainvoke_structured",
                new=llm,
            ),
        ):
            result = await follow_up_actions_node(state, config, store)

        assert result is state
        dynamic_context = last_await(llm).args[1][1].content
        assert dynamic_context.startswith("Connected apps: none\nCore capabilities: ")
        assert last_await(llm).kwargs["options"].reasoning is ReasoningLevel.OFF

    @pytest.mark.asyncio
    async def test_uses_last_4_messages_when_history_exceeds_4(self):
        messages = [HumanMessage(content=f"message {i}") for i in range(6)]
        state = _make_state(messages)
        config = _make_config(user_id="user-123")
        store = _make_store()

        captured_invocations = []
        follow_up = FollowUpActions(actions=["action1"])

        async def capture_invoke(_schema, msgs, *, label=None, config=None, options=None):
            captured_invocations.append(msgs)
            return follow_up

        with (
            patch(
                "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
                return_value=MagicMock(),
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.get_user_integration_capabilities",
                new=AsyncMock(
                    return_value=integration_models.UserIntegrationCapabilities(tool_names=[])
                ),
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.ainvoke_structured",
                new=capture_invoke,
            ),
        ):
            await follow_up_actions_node(state, config, store)

        assert len(captured_invocations) == 1
        llm_msgs = captured_invocations[0]
        # Two messages, not three — the context is carried once as a HumanMessage.
        assert len(llm_msgs) == 2
        assert isinstance(llm_msgs[0], SystemMessage)
        assert isinstance(llm_msgs[1], HumanMessage)

        # With 6 input messages and a window of 4, only messages 2-5 must appear.
        context_msg = llm_msgs[1]
        for i in range(2, 6):
            assert f"message {i}" in context_msg.content

        # Messages 0 and 1 must NOT appear — they were cut off.
        assert "message 0" not in context_msg.content
        assert "message 1" not in context_msg.content

    @pytest.mark.asyncio
    async def test_llm_failure_writes_empty_actions_and_returns_state(self):
        """The structured call raises — the except block degrades to empty actions."""
        messages = [
            HumanMessage(content="hi"),
            AIMessage(content="hello"),
        ]
        state = _make_state(messages)
        config = _make_config(user_id="user-123")
        store = _make_store()

        written_values = []
        mock_writer = MagicMock(side_effect=written_values.append)

        with (
            patch(
                "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
                return_value=mock_writer,
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.get_user_integration_capabilities",
                new=AsyncMock(
                    return_value=integration_models.UserIntegrationCapabilities(tool_names=[])
                ),
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.ainvoke_structured",
                new=AsyncMock(side_effect=RuntimeError("LLM timeout")),
            ),
        ):
            result = await follow_up_actions_node(state, config, store)

        assert result is state
        assert {"follow_up_actions": []} in written_values

    @pytest.mark.asyncio
    async def test_second_write_failure_does_not_raise(self):
        """Writer succeeds for completion marker but fails for follow_up_actions."""
        state = _make_state([HumanMessage(content="hi")])
        config = _make_config()
        store = _make_store()

        call_count = [0]

        def failing_second_write(value):
            call_count[0] += 1
            if call_count[0] > 1:
                raise RuntimeError("stream closed after first write")

        mock_writer = MagicMock(side_effect=failing_second_write)

        with patch(
            "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
            return_value=mock_writer,
        ):
            result = await follow_up_actions_node(state, config, store)

        assert result is state
        assert call_count[0] == 2

    @pytest.mark.asyncio
    async def test_actions_streamed_not_stored_in_state(self):
        """Follow-up actions must be sent via writer, never modifying state."""
        messages = [
            HumanMessage(content="What meetings do I have?"),
            AIMessage(content="You have a meeting at 3pm."),
        ]
        state = _make_state(messages)
        original_messages = list(state["messages"])
        config = _make_config(user_id="user-456")
        store = _make_store()

        follow_up = FollowUpActions(actions=["Add another meeting", "Cancel meeting"])

        with (
            patch(
                "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
                return_value=MagicMock(),
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.get_user_integration_capabilities",
                new=AsyncMock(
                    return_value=integration_models.UserIntegrationCapabilities(tool_names=[])
                ),
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.ainvoke_structured",
                new=AsyncMock(return_value=follow_up),
            ),
        ):
            result = await follow_up_actions_node(state, config, store)

        assert result is state
        # State messages should be unchanged — actions go only through the writer
        assert result["messages"] == original_messages


NODE = "app.agents.core.nodes.follow_up_actions_node"
LLM_CLIENT = "app.agents.llm.client"


class TestGenerateFollowUpActionsNeverRaises:
    @pytest.mark.regression
    async def test_a_failing_capabilities_fetch_yields_no_actions_and_an_error(self) -> None:
        llm = AsyncMock()
        with (
            patch(
                f"{NODE}.get_user_integration_capabilities",
                new=AsyncMock(side_effect=RuntimeError("capabilities down")),
            ),
            patch(f"{NODE}.ainvoke_structured", new=llm),
        ):
            async with captured_wide_event() as event:
                actions = await generate_follow_up_actions(
                    "ctx", "user-123", _make_config(), conversation_id=None
                )

        assert actions == []
        llm.assert_not_awaited()
        (error,) = [e for e in event["errors"] if e.get("error") == "capabilities down"]
        assert error["user_id"] == "user-123"
        assert error["error_type"] == "RuntimeError"

    async def test_an_llm_failure_is_logged_as_an_error(self) -> None:
        with (
            patch(
                f"{NODE}.get_user_integration_capabilities",
                new=AsyncMock(return_value=integration_models.UserIntegrationCapabilities()),
            ),
            patch(f"{NODE}.ainvoke_structured", new=AsyncMock(side_effect=ValueError("bad json"))),
        ):
            async with captured_wide_event() as event:
                actions = await generate_follow_up_actions(
                    "ctx", "user-123", _make_config(), conversation_id=None
                )

        assert actions == []
        assert [e["error_type"] for e in event["errors"]] == ["ValueError"]

    async def test_the_failure_is_logged_with_its_message_and_the_users_id(self) -> None:
        with (
            patch(
                f"{NODE}.get_user_integration_capabilities",
                new=AsyncMock(return_value=integration_models.UserIntegrationCapabilities()),
            ),
            patch(f"{NODE}.ainvoke_structured", new=AsyncMock(side_effect=ValueError("bad json"))),
        ):
            async with captured_wide_event() as event:
                await generate_follow_up_actions(
                    "ctx", "user-123", _make_config(), conversation_id=None
                )

        (error,) = event["errors"]
        assert error["msg"] == f"{LogTag.AGENT} Follow-up action generation failed"
        assert error["user_id"] == "user-123"
        assert error["error"] == "bad json"

    async def test_a_provider_that_never_answers_is_given_up_on_with_no_actions(self) -> None:
        async def never(_messages: object) -> FollowUpActions:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        with (
            patch(
                f"{NODE}.get_user_integration_capabilities",
                new=AsyncMock(return_value=integration_models.UserIntegrationCapabilities()),
            ),
            patch(f"{NODE}.FOLLOW_UP_ACTIONS_TIMEOUT_SECONDS", 0.01),
            patch(f"{LLM_CLIENT}._structured_runnable", return_value=RunnableLambda(never)),
            patch(f"{LLM_CLIENT}._structured_fallback", return_value=None),
        ):
            async with asyncio.timeout(5), captured_wide_event() as event:
                actions = await generate_follow_up_actions(
                    "ctx", "user-123", _make_config(), conversation_id=None
                )

        assert actions == []
        assert "TimeoutError" in [e.get("error_type") for e in event["errors"]]

    async def test_capabilities_are_read_for_the_asking_user(self) -> None:
        capabilities = AsyncMock(
            return_value=integration_models.UserIntegrationCapabilities(tool_names=["a_tool"])
        )
        llm = AsyncMock(return_value=FollowUpActions(actions=["Do it"]))
        with (
            patch(f"{NODE}.get_user_integration_capabilities", new=capabilities),
            patch(f"{NODE}.ainvoke_structured", new=llm),
        ):
            actions = await generate_follow_up_actions(
                "ctx", "user-123", _make_config(), conversation_id=None
            )

        assert actions == ["Do it"]
        capabilities.assert_awaited_once_with("user-123")


def _call(name: str) -> dict[str, object]:
    return {"name": name, "args": {}, "id": f"call-{name}", "type": "tool_call"}


class TestDelegatedToExecutor:
    def test_a_call_to_the_executor_this_turn_is_delegation(self) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="hi"),
            AIMessage(content="", tool_calls=[_call(CALL_EXECUTOR_NAME)]),
        ]
        assert _delegated_to_executor(messages) is True

    def test_a_call_to_another_tool_is_not_delegation(self) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="hi"),
            AIMessage(content="", tool_calls=[_call("web_search")]),
        ]
        assert _delegated_to_executor(messages) is False

    def test_a_non_ai_message_before_the_call_does_not_hide_it(self) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="hi"),
            ToolMessage(content="ok", tool_call_id="x"),
            AIMessage(content="", tool_calls=[_call(CALL_EXECUTOR_NAME)]),
        ]
        assert _delegated_to_executor(messages) is True

    def test_a_delegation_before_the_last_human_turn_does_not_count(self) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="first"),
            AIMessage(content="", tool_calls=[_call(CALL_EXECUTOR_NAME)]),
            HumanMessage(content="second"),
            AIMessage(content="plain reply"),
        ]
        assert _delegated_to_executor(messages) is False


def _ai_calling(name: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": {}, "id": f"call-{name}"}])


class TestExecutorDelegationSkip:
    """A turn handed to the executor gets its follow-ups from the executor, not from comms."""

    @staticmethod
    async def _run(messages: list) -> tuple[list, AsyncMock]:
        written: list = []
        generate = AsyncMock(return_value=["Next step"])
        with (
            patch(
                "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
                return_value=MagicMock(side_effect=written.append),
            ),
            patch(
                "app.agents.core.nodes.follow_up_actions_node.generate_follow_up_actions",
                new=generate,
            ),
        ):
            await follow_up_actions_node(_make_state(messages), _make_config(), _make_store())
        return written, generate

    @pytest.mark.asyncio
    async def test_an_executor_call_after_tool_traffic_skips_follow_ups(self) -> None:
        written, generate = await self._run(
            [
                HumanMessage(content="Book my flight"),
                _ai_calling("search_flights"),
                ToolMessage(content="3 flights", tool_call_id="call-search_flights"),
                _ai_calling("call_executor"),
            ]
        )

        assert written == [{"main_response_complete": True}]
        generate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_turn_calling_other_tools_still_gets_follow_ups(self) -> None:
        written, generate = await self._run(
            [HumanMessage(content="Weather?"), _ai_calling("get_weather")]
        )

        assert written == [{"main_response_complete": True}, {"follow_up_actions": ["Next step"]}]
        generate.assert_awaited_once()


class TestPreviousActionsContext:
    """Suggestions already shown in this conversation ride in the dynamic context."""

    async def test_the_threads_previous_actions_are_rendered_into_the_context(
        self, previous_actions_lookup: AsyncMock
    ) -> None:
        previous_actions_lookup.return_value = ["Book the room", "Invite Sam"]
        llm = AsyncMock(return_value=FollowUpActions(actions=["Draft the reply"]))
        state = _make_state([HumanMessage(content="hi"), AIMessage(content="hello")])
        with (
            patch(f"{NODE}.current_stream_writer", return_value=MagicMock()),
            patch(
                f"{NODE}.get_user_integration_capabilities",
                new=AsyncMock(
                    return_value=integration_models.UserIntegrationCapabilities(
                        tool_names=["GMAIL_RAW_SLUG"],
                        capabilities={
                            "gmail": integration_models.IntegrationCapability(
                                name="Gmail", tools=[]
                            )
                        },
                    )
                ),
            ),
            patch(f"{NODE}.ainvoke_structured", new=llm),
        ):
            await follow_up_actions_node(state, _make_config(user_id="user-123"), _make_store())

        # Keyed on the run's user and its TRUE conversation id (never the
        # checkpoint thread_id), over a trailing window the repository slices on.
        assert _PREVIOUS_ACTIONS_MESSAGE_WINDOW == 10
        previous_actions_lookup.assert_awaited_once_with("user-123", "conv-abc", window=10)
        dynamic_context = last_await(llm).args[1][1].content
        assert dynamic_context.startswith(
            "Connected apps: Gmail\n"
            "Core capabilities: Todos, Reminders, Workflows, Memory, Web Search, Weather, Workspace Files, Browser\n"
            "Previously suggested actions (already shown to the user): "
            "['Book the room', 'Invite Sam']\n"
            "Context: "
        )
        assert "GMAIL_RAW_SLUG" not in dynamic_context

    @pytest.mark.parametrize(
        ("user_id", "conversation_id"), [("user-123", None), (None, "conv-abc")]
    )
    async def test_the_lookup_needs_both_a_user_and_a_conversation(
        self, previous_actions_lookup: AsyncMock, user_id: str | None, conversation_id: str | None
    ) -> None:
        llm = AsyncMock(return_value=FollowUpActions(actions=["Draft the reply"]))
        with (
            patch(
                f"{NODE}.get_user_integration_capabilities",
                new=AsyncMock(return_value=integration_models.UserIntegrationCapabilities()),
            ),
            patch(f"{NODE}.ainvoke_structured", new=llm),
        ):
            actions = await generate_follow_up_actions(
                "CONTEXT", user_id, {"configurable": {}}, conversation_id=conversation_id
            )

        assert actions == ["Draft the reply"]
        previous_actions_lookup.assert_not_awaited()
        assert (
            "Previously suggested actions (already shown to the user): []"
            in last_await(llm).args[1][1].content
        )

    async def test_a_failing_lookup_yields_no_actions_and_an_error(
        self, previous_actions_lookup: AsyncMock
    ) -> None:
        previous_actions_lookup.side_effect = RuntimeError("database down")
        llm = AsyncMock()
        with (
            patch(
                f"{NODE}.get_user_integration_capabilities",
                new=AsyncMock(return_value=integration_models.UserIntegrationCapabilities()),
            ),
            patch(f"{NODE}.ainvoke_structured", new=llm),
        ):
            async with captured_wide_event() as event:
                actions = await generate_follow_up_actions(
                    "CONTEXT", "user-123", _make_config(), conversation_id="conv-abc"
                )

        assert actions == []
        llm.assert_not_awaited()
        (error,) = [e for e in event["errors"] if e.get("error") == "database down"]
        assert error["user_id"] == "user-123"


class TestThePresenceNoteIsNotContext:
    """GAIA's surface-change note is not part of the exchange follow-ups react to."""

    async def test_the_note_never_reaches_the_follow_up_context(self) -> None:
        note = mark(
            HumanMessage(content="[Surface change: now on Telegram.]"), PRESENCE_NOTE_MARKER
        )
        messages = [
            HumanMessage(content="first question"),
            AIMessage(content="first answer"),
            note,
            HumanMessage(content="Weather?"),
            AIMessage(content="Sunny."),
        ]

        _, generate = await TestExecutorDelegationSkip._run(messages)

        context = last_await(generate).args[0]
        assert "Surface change" not in context
        # The note does not take a slot in the four-message window either.
        assert "first question" in context


class TestFollowUpPromptCacheAndSkipShape:
    """Prompt prefix clears OpenAI's 1,024-token cache floor and skips dead-simple confirmations."""

    def test_static_prompt_clears_openai_cache_threshold_and_has_clean_hygiene(self) -> None:
        import json

        enc = tiktoken.get_encoding("o200k_base")
        sys_tokens = len(enc.encode(SUGGEST_FOLLOW_UP_ACTIONS))
        tool_tokens = len(enc.encode(json.dumps(convert_to_openai_tool(FollowUpActions))))
        assert sys_tokens >= FOLLOW_UP_MIN_CACHE_TOKENS, (
            f"SUGGEST_FOLLOW_UP_ACTIONS is {sys_tokens} tokens; must be >= "
            f"{FOLLOW_UP_MIN_CACHE_TOKENS} so OpenAI prompt caching activates across users."
        )
        assert sys_tokens + tool_tokens >= 1_152
        assert "—" not in SUGGEST_FOLLOW_UP_ACTIONS
        assert "–" not in SUGGEST_FOLLOW_UP_ACTIONS

    @pytest.mark.parametrize(
        "reply",
        [
            'Added "buy milk" to your todos.',
            'Marked "buy milk" done.',
            'Checked off "buy milk".',
            "Deleted that todo.",
            "Canceled that reminder.",
            'Added "Dentist" to your calendar for Mon, Aug 10, 9:00 AM to 10:30 AM.',
            "Removed that event from your calendar.",
            "I've canceled that reminder.",
            "I've marked that todo done.",
            "Rescheduled Dentist to 3:00 PM.",
            "Snoozed that reminder for 15 minutes.",
        ],
    )
    def test_skip_for_reply_shape_skips_terse_one_line_crud_confirmations(self, reply: str) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="do it"),
            AIMessage(content=reply),
        ]
        assert _skip_for_reply_shape(messages) is True

    def test_skip_for_reply_shape_skips_tier_a_fast_path_regardless_of_length(self) -> None:
        long_title = "Quarterly finance review and vendor contract renewal " * 3
        fast_msg = AIMessage(
            content=f'Added "{long_title}" to your calendar for Mon, Aug 10, 9:00 AM to 10:30 AM.',
            response_metadata={
                "comms_narrator": "fast_path",
                "comms_narrator_tool": "GOOGLECALENDAR_CUSTOM_CREATE_EVENT",
            },
        )
        assert len(str(fast_msg.content)) > 120
        assert _skip_for_reply_shape([HumanMessage(content="book it"), fast_msg]) is True

    @pytest.mark.parametrize(
        "reply",
        [
            "Hey! What are we tackling today?",
            "Hello there, good to see you.",
            'Added "buy milk" to your todos. Want a reminder too?',
            "Sure, I've scheduled the meeting for tomorrow at 10am.",
            "Keep it to three short lines: one detail from their work, the problem you solve, and a low-friction question.",
            "You have two urgent emails:\n- Maya Lin about the lease\n- CloudHost invoice overdue",
            "Sunny and 72F right now.",
        ],
    )
    def test_skip_for_reply_shape_preserves_greetings_questions_and_advice(
        self, reply: str
    ) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="hi"),
            AIMessage(content=reply),
        ]
        assert _skip_for_reply_shape(messages) is False

    @pytest.mark.asyncio
    async def test_node_skips_llm_call_for_tier_a_fast_confirmation(self) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="Cancel my Dentist event"),
            AIMessage(
                content="Removed that event from your calendar.",
                response_metadata={
                    "comms_narrator": "fast_path",
                    "comms_narrator_tool": "GOOGLECALENDAR_CUSTOM_DELETE_EVENT",
                },
            ),
        ]
        written: list[object] = []
        llm = AsyncMock()
        with (
            patch(
                f"{NODE}.current_stream_writer",
                return_value=MagicMock(side_effect=written.append),
            ),
            patch(f"{NODE}.ainvoke_structured", new=llm),
        ):
            await follow_up_actions_node(_make_state(messages), _make_config(), _make_store())

        llm.assert_not_awaited()
        assert written == [{"main_response_complete": True}, {"follow_up_actions": []}]
