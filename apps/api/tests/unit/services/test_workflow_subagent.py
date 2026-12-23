"""What the workflow-authoring subagent hands back, and the lane it runs on.

The runner replaces the prepare/execute pair the oauth-registered subagents use,
so the two things every handoff has to get right are its own here: it must
inherit the executor's configurable (and with it the run's resolved lane), and it
must never hand create_workflow an empty string as if it were a draft.
"""

from dataclasses import dataclass
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import (
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.messages.base import TextAccessor
from langgraph.errors import GraphRecursionError
from langgraph.graph.state import CompiledStateGraph
import pytest

from app.agents.context.assemble import AssembledContext
from app.agents.core.held_replies import HeldReplies
from app.agents.tools.core.registry import ToolRegistry
from app.constants.agents import NO_ANSWER_NOTICE
from app.constants.llm import WORKFLOW_SUBAGENT_RECURSION_LIMIT, LLMProviderName
from app.helpers.agent_helpers import AgentIdentity, AgentThread
from app.models.agent_models import AgentConfigurable
from app.models.execute_models import ToolEffect
from app.services.workflow.workflow_subagent import (
    WORKFLOW_SUBAGENT_CATEGORY,
    SubagentRunContext,
    WorkflowSubagentRunner,
    register_workflow_subagent_tools,
)
from tests.helpers import last_await

_MOD = "app.services.workflow.workflow_subagent"

# The runner still consumes messages through the deprecated ``.text()`` method
# call; the suite escalates warnings to errors, so the tests exercising it
# locally silence exactly that warning.
_TEXT_DEPRECATION = "ignore::langchain_core._api.deprecation.LangChainDeprecationWarning"


class _NoTextChunk(AIMessageChunk):
    """A chunk whose text attribute is absent, forcing the str(content) path."""

    @property
    def text(self) -> TextAccessor:
        raise AttributeError("no text here")


class _FalsyToolMessage(ToolMessage):
    def __bool__(self) -> bool:
        return False


@dataclass
class _Run:
    """One execute() call: what it returned and the two calls it made."""

    result: str
    build_config: AsyncMock
    stream_turn: AsyncMock
    assemble: AsyncMock


async def _execute(draft: str, base_configurable: AgentConfigurable | None = None) -> _Run:
    """Drive execute() with everything outside it stubbed at its seams."""
    build_config = AsyncMock(return_value={"configurable": {"thread_id": "workflow_t1"}})
    stream_turn = AsyncMock(return_value=(draft, False))
    assemble = AsyncMock(
        return_value=AssembledContext(
            stable=SystemMessage(content="ctx", additional_kwargs={"dynamic_context": True}),
            volatile=None,
        )
    )
    with (
        patch(f"{_MOD}.get_workflow_subagent", new_callable=AsyncMock, return_value=MagicMock()),
        patch(f"{_MOD}.build_agent_config", build_config),
        patch(f"{_MOD}.assemble_context", assemble),
        patch(
            f"{_MOD}.build_connected_integrations_hint",
            new_callable=AsyncMock,
            return_value="connected: none",
        ),
        patch.object(WorkflowSubagentRunner, "_stream_turn", stream_turn),
        patch.object(
            WorkflowSubagentRunner,
            "_draft_correction_needed",
            new_callable=AsyncMock,
            return_value=None,
        ),
    ):
        result = await WorkflowSubagentRunner.execute(
            task="every monday, summarize my inbox",
            user_id="u1",
            thread_id="t1",
            context=SubagentRunContext(
                user_name="Dev", user_timezone="UTC", base_configurable=base_configurable
            ),
        )
    return _Run(
        result=result, build_config=build_config, stream_turn=stream_turn, assemble=assemble
    )


@pytest.mark.unit
class TestTheDraftItHandsBack:
    async def test_a_valid_draft_is_returned_verbatim(self) -> None:
        run = await _execute('{"title": "Inbox digest"}')

        assert run.result == '{"title": "Inbox digest"}'

    async def test_an_empty_answer_becomes_a_terminal_string_not_an_empty_draft(self) -> None:
        """create_workflow reads this as the agent's answer; "" would look like a successful run producing nothing."""
        run = await _execute("")

        assert run.result == NO_ANSWER_NOTICE.format(name="The workflow assistant")


@pytest.mark.unit
class TestTheLaneItInherits:
    async def test_it_runs_on_its_parents_configurable(self) -> None:
        """The executor's bag carries the run's resolved lane, or a pro user's authoring silently drops to the default model."""
        parent: AgentConfigurable = {
            "user_id": "u1",
            "lane": {
                "provider": LLMProviderName.OPENROUTER,
                "model": "paid/model",
                "reasoning": None,
                "provider_pin": None,
                "max_input_tokens": 200_000,
            },
        }

        run = await _execute('{"title": "x"}', base_configurable=parent)

        assert run.build_config.call_args.kwargs == {
            "identity": AgentIdentity(
                conversation_id="t1",
                user={"user_id": "u1", "email": None, "name": "Dev", "timezone": "UTC"},
                agent_name="workflow_agent",
            ),
            "thread": AgentThread(
                thread_id="workflow_t1",
                subagent_id="workflow_agent",
                base_configurable=parent,
            ),
        }

    async def test_the_first_turn_carries_the_task_its_context_and_a_clock(self) -> None:
        """The graph's first state is the whole brief: prompt, assembled context, the request and today's date."""
        run = await _execute('{"title": "x"}')

        state = run.stream_turn.call_args_list[0].args[1]
        assert state["intent"] == "every monday, summarize my inbox"
        assert state["integration_usernames"] == {}
        system, context, request, clock = state["messages"]
        assert isinstance(system, SystemMessage)
        assert context.content == "ctx"
        assert isinstance(request, HumanMessage)
        assert (
            request.content == "connected: none\n\n---\n\nRequest: every monday, summarize my inbox"
        )
        assert isinstance(clock, BaseMessage)

    async def test_its_context_is_recalled_for_this_task_and_this_user(self) -> None:
        """Memory and section recall must search on the request being authored, for the caller, not an empty query."""
        run = await _execute('{"title": "x"}')

        (section_context,) = last_await(run.assemble).args
        assert section_context.query == "every monday, summarize my inbox"
        assert section_context.user_id == "u1"

    async def test_authoring_runs_on_a_capped_step_budget(self) -> None:
        """A wandering model must reach the forced-finalize fallback quickly, not burn a full agent's recursion budget."""
        run = await _execute('{"title": "x"}')

        config = run.stream_turn.call_args.args[2]
        assert config["recursion_limit"] == WORKFLOW_SUBAGENT_RECURSION_LIMIT

    async def test_the_context_stream_writer_reaches_the_streaming_loop(self) -> None:
        """The caller's writer forwards tool entries to the chat UI; a runner that drops it streams nothing, silently."""
        writer = MagicMock()
        with (
            patch(
                f"{_MOD}.get_workflow_subagent", new_callable=AsyncMock, return_value=MagicMock()
            ),
            patch(f"{_MOD}.build_agent_config", AsyncMock(return_value={"configurable": {}})),
            patch(
                f"{_MOD}.assemble_context",
                new_callable=AsyncMock,
                return_value=AssembledContext(
                    stable=SystemMessage(
                        content="ctx", additional_kwargs={"dynamic_context": True}
                    ),
                    volatile=None,
                ),
            ),
            patch(
                f"{_MOD}.build_connected_integrations_hint",
                new_callable=AsyncMock,
                return_value="connected: none",
            ),
            patch.object(
                WorkflowSubagentRunner,
                "_stream_turn",
                AsyncMock(return_value=('{"title": "x"}', False)),
            ) as stream_turn,
            patch.object(
                WorkflowSubagentRunner,
                "_draft_correction_needed",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            await WorkflowSubagentRunner.execute(
                task="t",
                user_id="u1",
                thread_id="t1",
                context=SubagentRunContext(stream_writer=writer),
            )

        assert stream_turn.call_args.args[3] is writer


@pytest.mark.unit
class TestExecuteLogPins:
    async def test_execution_log_is_exact(self) -> None:
        # Drive through the shared stub helper so every seam execute() awaits is
        # mocked; this test only pins the log line.
        with (
            patch(
                f"{_MOD}.get_workflow_subagent", new_callable=AsyncMock, return_value=MagicMock()
            ),
            patch(f"{_MOD}.build_agent_config", AsyncMock(return_value={"configurable": {}})),
            patch(f"{_MOD}.assemble_context", new_callable=AsyncMock) as assemble,
            patch(
                f"{_MOD}.build_connected_integrations_hint",
                new_callable=AsyncMock,
                return_value="connected: none",
            ),
            patch.object(
                WorkflowSubagentRunner,
                "_stream_turn",
                AsyncMock(return_value=('{"title": "x"}', False)),
            ),
            patch.object(
                WorkflowSubagentRunner,
                "_draft_correction_needed",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch("app.services.workflow.workflow_subagent.log") as log,
        ):
            assemble.return_value = AssembledContext(
                stable=SystemMessage(content="ctx", additional_kwargs={"dynamic_context": True}),
                volatile=None,
            )
            await WorkflowSubagentRunner.execute(task="t", user_id="u1", thread_id="t1")

        exec_logs = [
            c
            for c in log.info.call_args_list
            if "Executing workflow subagent task" in str(c.args[0])
        ]
        assert len(exec_logs) == 1
        assert exec_logs[0].kwargs["task_length"] == len("t")


class _StreamGraph:
    """Minimal astream stand-in yielding pre-built (mode, payload) events."""

    def __init__(self, events: list[Any]) -> None:
        self._events = events

    async def astream(self, state: dict, stream_mode: Any = None, config: Any = None) -> Any:
        for event in self._events:
            yield event


@pytest.mark.unit
class TestConsumeMessageChunk:
    def test_a_silent_chunk_is_ignored(self) -> None:
        held = HeldReplies()

        WorkflowSubagentRunner._consume_message_chunk(
            (AIMessageChunk(content="hidden", id="m1"), {"silent": True}), MagicMock(), held
        )

        assert held.reply_text() == ""

    def test_an_ai_chunks_text_is_held_as_the_reply(self) -> None:
        held = HeldReplies()

        WorkflowSubagentRunner._consume_message_chunk(
            (AIMessageChunk(content="Hello", id="m1"), {}), None, held
        )

        assert held.reply_text() == "Hello"

    def test_an_empty_ai_chunk_holds_nothing(self) -> None:
        held = HeldReplies()

        WorkflowSubagentRunner._consume_message_chunk(
            (AIMessageChunk(content="", id="m1"), {}), MagicMock(), held
        )

        assert held.reply_text() == ""

    def test_text_beside_a_tool_call_is_not_the_reply(self) -> None:
        """Regression: narration before a tool call was handed to the JSON parser as part of the reply."""
        held = HeldReplies()
        narrating = AIMessageChunk(
            content="Let me look that up.",
            id="m1",
            tool_call_chunks=[{"name": "lookup", "args": "{}", "id": "tc1", "index": 0}],
        )

        WorkflowSubagentRunner._consume_message_chunk((narrating, {}), None, held)
        WorkflowSubagentRunner._consume_message_chunk(
            (AIMessageChunk(content="the draft", id="m2"), {}), None, held
        )

        assert held.reply_text() == "the draft"

    @pytest.mark.filterwarnings(_TEXT_DEPRECATION)
    def test_a_tool_result_is_streamed_as_tool_output(self) -> None:
        writer = MagicMock()
        held = HeldReplies()

        WorkflowSubagentRunner._consume_message_chunk(
            (ToolMessage(content="tool ran", tool_call_id="tc1"), {}), writer, held
        )

        writer.assert_called_once_with(
            {"tool_output": {"tool_call_id": "tc1", "output": "tool ran"}}
        )
        assert held.reply_text() == ""

    def test_a_tool_result_without_a_writer_changes_nothing(self) -> None:
        held = HeldReplies()

        WorkflowSubagentRunner._consume_message_chunk(
            (ToolMessage(content="tool ran", tool_call_id="tc1"), {}), None, held
        )

        assert held.reply_text() == ""

    def test_a_block_list_content_is_unwrapped_via_text_not_str(self) -> None:
        """Text extracts the blocks' text; str(content) would ship the raw repr of the block list to the user."""
        held = HeldReplies()
        chunk = AIMessageChunk(content=[{"type": "text", "text": "abc", "index": 0}], id="m1")

        WorkflowSubagentRunner._consume_message_chunk((chunk, {}), None, held)

        assert held.reply_text() == "abc"


@pytest.mark.unit
class TestEmitUpdateEntries:
    async def test_each_new_tool_entry_is_streamed(self) -> None:
        entries = [
            ("tc1", {"tool_name": "search_triggers"}),
            ("tc2", {"tool_name": "list_workflows"}),
        ]
        writer = MagicMock()
        with patch(
            f"{_MOD}.extract_tool_entries_from_update",
            new_callable=AsyncMock,
            return_value=entries,
        ) as extract:
            await WorkflowSubagentRunner._emit_update_entries(
                {"node": {"messages": []}}, writer, emitted_tool_calls={"tc0"}
            )

        extract.assert_awaited_once_with(state_update={"messages": []}, emitted_tool_calls={"tc0"})
        assert [c.args[0] for c in writer.call_args_list] == [
            {"tool_data": {"tool_name": "search_triggers"}},
            {"tool_data": {"tool_name": "list_workflows"}},
        ]

    async def test_no_writer_still_consumes_the_entries(self) -> None:
        with patch(
            f"{_MOD}.extract_tool_entries_from_update",
            new_callable=AsyncMock,
            return_value=[("tc1", {"tool_name": "search_triggers"})],
        ):
            await WorkflowSubagentRunner._emit_update_entries(
                {"node": {"messages": []}}, None, set()
            )


@pytest.mark.unit
class TestStreamTurnModes:
    @staticmethod
    async def _run(events: list[Any]) -> tuple[str, bool, MagicMock]:
        writer = MagicMock()
        with patch(
            f"{_MOD}.extract_tool_entries_from_update",
            new_callable=AsyncMock,
            return_value=[("tc1", {"tool_name": "search_triggers"})],
        ):
            message, hit_limit = await WorkflowSubagentRunner._stream_turn(
                cast(CompiledStateGraph, _StreamGraph(events)), {}, {}, writer, set()
            )
        return message, hit_limit, writer

    @pytest.mark.filterwarnings(_TEXT_DEPRECATION)
    async def test_updates_messages_and_custom_events_are_each_dispatched(self) -> None:
        entry = {"tool_name": "search_triggers"}
        message, hit_limit, writer = await self._run(
            [
                ("updates", {"node": {"messages": []}}),
                ("messages", (AIMessageChunk(content="Hi "), {})),
                ("custom", {"step": 1}),
                ("bogus",),
                ("messages", (AIMessageChunk(content="there"), {})),
            ]
        )

        assert message == "Hi there"
        assert hit_limit is False
        assert [c.args[0] for c in writer.call_args_list] == [
            {"tool_data": entry},
            {"step": 1},
        ]

    @pytest.mark.filterwarnings(_TEXT_DEPRECATION)
    async def test_a_recursion_error_returns_the_partial_text_and_the_hit_flag(self) -> None:
        class _RecursingGraph(_StreamGraph):
            async def astream(
                self, state: dict, stream_mode: Any = None, config: Any = None
            ) -> Any:
                yield ("messages", (AIMessageChunk(content="partial"), {}))
                raise GraphRecursionError

        writer = MagicMock()
        message, hit_limit = await WorkflowSubagentRunner._stream_turn(
            cast(CompiledStateGraph, _RecursingGraph([])), {}, {}, writer, set()
        )

        assert message == "partial"
        assert hit_limit is True

    @pytest.mark.filterwarnings(_TEXT_DEPRECATION)
    async def test_the_dedup_set_and_writer_are_forwarded_intact(self) -> None:
        """A dropped emitted-tool-calls set re-streams already-seen entries; a dropped writer silently kills streaming."""
        writer = MagicMock()
        dedup = {"tc0"}
        with (
            patch(
                f"{_MOD}.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ) as extract,
            patch.object(
                WorkflowSubagentRunner,
                "_consume_message_chunk",
                return_value="",
            ) as consume,
        ):
            await WorkflowSubagentRunner._stream_turn(
                cast(
                    CompiledStateGraph,
                    _StreamGraph(
                        [
                            ("updates", {"node": {"messages": []}}),
                            ("messages", (AIMessageChunk(content="Hi"), {})),
                        ]
                    ),
                ),
                {},
                {},
                writer,
                dedup,
            )

        assert last_await(extract).kwargs["emitted_tool_calls"] == dedup
        assert consume.call_args.args[1] is writer

    @pytest.mark.filterwarnings(_TEXT_DEPRECATION)
    async def test_a_custom_event_with_no_writer_is_ignored_not_fatal(self) -> None:
        message, hit_limit = await WorkflowSubagentRunner._stream_turn(
            cast(CompiledStateGraph, _StreamGraph([("custom", {"step": 1})])), {}, {}, None, set()
        )

        assert message == ""
        assert hit_limit is False


class TestTheToolsItRegisters:
    def test_its_tools_keep_their_read_effect_and_reviewed_risk_over_the_executors_copies(
        self,
    ) -> None:
        """Its category re-registers names the executor's categories hold; the name index then serves these copies, so they must be classified too."""
        registry = ToolRegistry()
        registry._initialize_categories()

        register_workflow_subagent_tools(registry)
        register_workflow_subagent_tools(registry)

        assert WORKFLOW_SUBAGENT_CATEGORY in registry._categories
        category = registry.get_category_by_space(WORKFLOW_SUBAGENT_CATEGORY)
        assert category is not None
        assert {tool.name for tool in category.tools} == {
            "search_triggers",
            "list_workflows",
            "find_integrations",
            "search_integration_tools",
        }
        for name in ("search_triggers", "list_workflows", "find_integrations"):
            meta = registry.get_tool_meta(name)
            assert meta is not None
            assert (registry.get_category_of_tool(name), meta.effect, meta.destructive) == (
                WORKFLOW_SUBAGENT_CATEGORY,
                ToolEffect.READ,
                False,
            )
