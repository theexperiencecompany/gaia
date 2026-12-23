"""
Tests for the agent routing logic (should_continue) in create_agent.

The should_continue function is a closure inside create_agent. These tests
verify routing behavior by calling create_agent with a minimal LLM/tool setup
and inspecting what happens when the compiled graph is invoked with states
that have or don't have tool_calls on the last AIMessage.
"""

from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.errors import GraphRecursionError
from pydantic import ValidationError
import pytest

from app.agents.prompts.task_run_prompts import TASK_REARM_BRIEF
from app.constants.agents import (
    PLAYBOOK_CHECK_TAG,
    PLAYBOOK_DECISION_NUDGE_MESSAGE,
    TASK_WAKES_AGAIN_TAG,
    AgentTag,
    leading_agent_tag,
)
from app.constants.general import FINISH_TASK_NAME
from app.constants.llm import STOP_ANSWER_METADATA_KEY
from app.override.langgraph_bigtool.agent_config import (
    AgentConfig,
    HookConfig,
    ToolRetrievalConfig,
)
from app.override.langgraph_bigtool.create_agent import create_agent
from app.override.langgraph_bigtool.utils import RetrieveToolsResult
from tests.helpers import BindableToolsFakeModel, unchecked


def _build_minimal_registry():
    @tool
    def dummy_tool(query: str) -> str:
        """Echo the query back for routing tests."""
        return f"result: {query}"

    return {"dummy_tool": dummy_tool}


def _make_mock_llm(response: AIMessage) -> BindableToolsFakeModel:
    """Create a fake LLM that always returns the given AIMessage."""
    return BindableToolsFakeModel(responses=[response])


def _extract_should_continue(builder):
    """Return the should_continue branch spec from the compiled graph's branches dict."""
    branches = builder.branches
    return branches.get("agent")


def _get_agent_branch_ends(builder) -> dict:
    """
    Extract the 'ends' dict from the agent node's BranchSpec in a StateGraph builder.

    builder.branches["agent"] is a dict keyed by branch condition name.
    Each value is a BranchSpec NamedTuple with field ends: dict[Hashable, str] | None.
    We merge all ends dicts from all branches on 'agent' into one mapping.
    """
    agent_branches = builder.branches.get("agent", {})
    merged: dict = {}
    for branch_spec in agent_branches.values():
        if branch_spec.ends:
            merged.update(branch_spec.ends)
    return merged


class TestShouldContinueLogicViaCreateAgent:
    """
    Tests for the routing logic in create_agent's should_continue closure.

    We verify routing by inspecting the compiled StateGraph's conditional edge
    path_map (stored in builder.branches["agent"].<BranchSpec>.ends).
    """

    @pytest.mark.asyncio
    async def test_agent_conditional_edge_is_registered(self):
        """The 'agent' node must have conditional edges registered in create_agent."""
        mock_llm = _make_mock_llm(AIMessage(content="done"))
        tool_registry = _build_minimal_registry()

        builder = create_agent(
            llm=mock_llm,
            tool_registry=tool_registry,
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool"],
            ),
            agent_config=AgentConfig(agent_name="test_agent"),
        )

        agent_branches = builder.branches.get("agent")
        assert agent_branches is not None, (
            "Expected 'agent' conditional edge to exist in StateGraph branches. "
            "If this fails, the routing structure in create_agent has changed."
        )
        assert len(agent_branches) > 0, "Expected at least one branch condition on 'agent' node."

    @pytest.mark.asyncio
    async def test_no_tool_calls_no_end_graph_hooks_path_map_lacks_end_graph_hooks(
        self,
    ):
        """When no end_graph_hooks, 'end_graph_hooks' must not appear in path_map."""
        mock_llm = _make_mock_llm(AIMessage(content="Here is your answer."))
        tool_registry = _build_minimal_registry()

        builder = create_agent(
            llm=mock_llm,
            tool_registry=tool_registry,
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool"],
            ),
            agent_config=AgentConfig(agent_name="test_agent"),
        )

        ends = _get_agent_branch_ends(builder)
        assert "end_graph_hooks" not in ends.values(), (
            "When no end_graph_hooks are provided, routing should not include "
            "'end_graph_hooks' in the path map. This will fail if create_agent "
            "incorrectly registers the end_graph_hooks node."
        )

    @pytest.mark.asyncio
    async def test_end_graph_hooks_present_appear_in_path_map(self):
        """When end_graph_hooks are provided, 'end_graph_hooks' must appear in path_map."""
        mock_llm = _make_mock_llm(AIMessage(content="Done."))
        tool_registry = _build_minimal_registry()

        async def mock_hook(state, config, store):
            return state

        builder = create_agent(
            llm=mock_llm,
            tool_registry=tool_registry,
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool"],
            ),
            agent_config=AgentConfig(agent_name="test_agent"),
            hooks_config=HookConfig(end_graph_hooks=[mock_hook]),
        )

        ends = _get_agent_branch_ends(builder)
        assert "end_graph_hooks" in ends.values(), (
            "When end_graph_hooks are provided, 'end_graph_hooks' must appear in "
            "the agent's conditional edge path_map. If this fails, create_agent "
            "is no longer registering end_graph_hooks routing."
        )

    @pytest.mark.asyncio
    async def test_tools_node_always_in_path_map(self):
        """'tools' must always be reachable from the agent's routing path map."""
        mock_llm = _make_mock_llm(AIMessage(content="test"))
        tool_registry = _build_minimal_registry()

        builder = create_agent(
            llm=mock_llm,
            tool_registry=tool_registry,
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool"],
            ),
            agent_config=AgentConfig(agent_name="test_agent"),
        )

        ends = _get_agent_branch_ends(builder)
        assert "tools" in ends.values(), (
            "'tools' must always be in the agent routing path map. "
            "If this fails, the create_agent routing logic has removed the tools route."
        )

    @pytest.mark.asyncio
    async def test_select_tools_in_path_map_when_retrieve_tools_enabled(self):
        """When retrieve_tools is enabled, 'select_tools' must be in the path map."""
        mock_llm = _make_mock_llm(AIMessage(content="test"))
        tool_registry = _build_minimal_registry()

        async def mock_retrieve(query: str, store=None, user_id=None) -> list:
            """Retrieve tools matching the query."""
            return []

        builder = create_agent(
            llm=mock_llm,
            tool_registry=tool_registry,
            tools_config=ToolRetrievalConfig(retrieve_tools_coroutine=mock_retrieve),
            agent_config=AgentConfig(agent_name="test_agent"),
        )

        ends = _get_agent_branch_ends(builder)
        assert "select_tools" in ends.values(), (
            "'select_tools' must be in path_map when retrieve_tools is enabled. "
            "If this fails, the conditional routing no longer supports tool retrieval."
        )

    @pytest.mark.asyncio
    async def test_select_tools_absent_when_retrieve_tools_disabled(self):
        """When disable_retrieve_tools=True, 'select_tools' must NOT be in path_map."""
        mock_llm = _make_mock_llm(AIMessage(content="test"))
        tool_registry = _build_minimal_registry()

        builder = create_agent(
            llm=mock_llm,
            tool_registry=tool_registry,
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool"],
            ),
            agent_config=AgentConfig(agent_name="test_agent"),
        )

        ends = _get_agent_branch_ends(builder)
        assert "select_tools" not in ends.values(), (
            "When disable_retrieve_tools=True, 'select_tools' must not appear in "
            "path_map. If this fails, the tool-retrieval routing is incorrectly "
            "registered even when disabled."
        )


class TestShouldContinueBehavior:
    """
    Tests for the should_continue routing behavior via real compiled graph execution.

    NOTE: The full behavioral test suite for routing lives in
    tests/integration/agents/test_graph_routing.py (TestGraphRouting).
    Only the unique scenario not covered there is kept here.

    Unique test here:
    - LLM empty tool_calls list → treated as plain text (not in integration suite)
    """

    def _compile_graph(self, llm, end_graph_hooks=None):
        """Build and compile a minimal create_agent graph for routing behaviour tests."""
        builder = create_agent(
            llm=llm,
            tool_registry=_build_minimal_registry(),
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool"],
            ),
            agent_config=AgentConfig(agent_name="test_agent"),
            hooks_config=HookConfig(end_graph_hooks=end_graph_hooks),
        )
        from langgraph.checkpoint.memory import MemorySaver

        return builder.compile(checkpointer=MemorySaver())

    @pytest.mark.asyncio
    async def test_empty_tool_calls_list_produces_no_tool_messages(self):
        graph = self._compile_graph(
            BindableToolsFakeModel(responses=[AIMessage(content="No tools needed.", tool_calls=[])])
        )
        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="hi")]},
            config={"configurable": {"thread_id": "t4"}},
        )

        tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
        assert len(tool_messages) == 0, "Empty tool_calls list must not route to tool node."

    @pytest.mark.asyncio
    async def test_tool_calls_route_to_tools_node(self):
        @tool
        def echo_tool(query: str) -> str:
            """Echo tool for routing test."""
            return f"echo: {query}"

        tool_call = {
            "name": "echo_tool",
            "args": {"query": "routing test"},
            "id": "call_route_001",
            "type": "tool_call",
        }
        llm = BindableToolsFakeModel(
            responses=[
                AIMessage(content="", tool_calls=[tool_call]),
                AIMessage(content="Done."),
            ]
        )
        builder = create_agent(
            llm=llm,
            tool_registry={"echo_tool": echo_tool},
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["echo_tool"],
            ),
            agent_config=AgentConfig(agent_name="test_agent"),
        )
        from langgraph.checkpoint.memory import MemorySaver

        graph = builder.compile(checkpointer=MemorySaver())

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="Use the tool")]},
            config={"configurable": {"thread_id": "t_tool_route"}},
        )

        tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
        assert len(tool_messages) >= 1, (
            "should_continue must route AIMessage with tool_calls to the tools node. "
            "No ToolMessage was produced — routing did not reach DynamicToolNode."
        )
        assert tool_messages[0].tool_call_id == "call_route_001", (
            f"ToolMessage.tool_call_id must match the AIMessage call ID 'call_route_001'. "
            f"Got: {tool_messages[0].tool_call_id!r}"
        )

    @pytest.mark.asyncio
    async def test_no_tool_calls_route_to_end(self):
        plain_response = AIMessage(content="Here is the answer, no tools needed.")
        llm = BindableToolsFakeModel(responses=[plain_response])
        graph = self._compile_graph(llm)

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="Just answer")]},
            config={"configurable": {"thread_id": "t_plain_route"}},
        )

        tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
        assert len(tool_messages) == 0, (
            "Plain text AIMessage must not route to the tools node. "
            f"Unexpected ToolMessages: {tool_messages}"
        )

        ai_messages = [m for m in result["messages"] if isinstance(m, AIMessage)]
        assert len(ai_messages) >= 1, "Expected at least one AIMessage in output."
        final_ai = ai_messages[-1]
        assert final_ai.content == "Here is the answer, no tools needed.", (
            f"Final AIMessage content must match the fake LLM response. Got: {final_ai.content!r}"
        )


#: A run for a task that wakes GAIA again on its own: it may finish on schedule with no work.
_WAKES_AGAIN_TASK = f"triage my inbox\n\n{TASK_WAKES_AGAIN_TAG}"


class TestFinishGateWiring:
    """The executor's finish gate, from the graph's side.

    tests/unit/agents/middleware/test_completion.py proves the gate's predicate and
    tests/integration/agents/test_harness_completion.py the journey. Neither pins the
    wiring in create_agent: that a refused plain stop goes through nudge_continue back
    to the agent, that a refused finish_task is a tool error that loops back, and that
    only an executor is gated. The gate has no count: the runner's stuck signals bound
    a run that keeps trying, so a graph driven alone is cut by its recursion limit.
    """

    def _compile_executor(self, llm, *, require_finish_to_end: bool = True):
        from langgraph.checkpoint.memory import MemorySaver

        builder = create_agent(
            llm=llm,
            tool_registry=_build_minimal_registry(),
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool"],
            ),
            hooks_config=HookConfig(require_finish_to_end=require_finish_to_end),
            agent_config=AgentConfig(agent_name="executor_agent"),
        )
        return builder.compile(checkpointer=MemorySaver())

    @staticmethod
    def _refusals(result) -> list[str]:
        """Collect what the gate said each time it sent a stop back: notices and refused finishes."""
        refused: list[str] = []
        for m in result["messages"]:
            text = m.content if isinstance(m.content, str) else ""
            if (
                isinstance(m, HumanMessage) and leading_agent_tag(text) is AgentTag.FINISH_GATE
            ) or (
                isinstance(m, ToolMessage) and m.name == FINISH_TASK_NAME and m.status == "error"
            ):
                refused.append(text)
        return refused

    @pytest.mark.asyncio
    async def test_a_stop_answered_in_place_of_the_model_is_never_sent_back(self):
        """A browser or budget stop ends the run: sending it back would only ask the model to go on."""
        stop = AIMessage(content="I couldn't reach shop.test: ERR_CONNECTION_REFUSED")
        stop.response_metadata[STOP_ANSWER_METADATA_KEY] = True
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[stop, AIMessage(content="Trying another site.")])
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="check shop.test")]},
            config={"configurable": {"thread_id": "gate-stop"}},
        )

        assert self._refusals(result) == []
        assert result["messages"][-1].content == stop.content

    @staticmethod
    def _finish(outcome: str | None = "schedule", *, of_a_task: bool = True) -> AIMessage:
        args: dict[str, object] = {"result": "ok"}
        if outcome is not None:
            args["outcome"] = outcome
        if of_a_task:
            args["record"] = {"log": "Looked", "now_true": "Nothing new."}
        return AIMessage(
            content="",
            tool_calls=[{"name": FINISH_TASK_NAME, "args": args, "id": "f1"}],
        )

    @staticmethod
    def _worked_thread() -> list[AnyMessage]:
        return [
            HumanMessage(content="triage my inbox"),
            AIMessage(content="", tool_calls=[{"name": "dummy_tool", "args": {}, "id": "c1"}]),
            ToolMessage(content="ok", tool_call_id="c1", name="dummy_tool"),
        ]

    @pytest.mark.asyncio
    async def test_a_plain_stop_of_a_tasks_run_is_sent_back_until_it_leaves_a_record(self):
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[AIMessage(content="All done."), self._finish()])
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=_WAKES_AGAIN_TASK)]},
            config={"configurable": {"thread_id": "gate-1"}},
        )

        [refusal] = self._refusals(result)
        assert "Not finished: a run of a task ends with finish_task and its record" in refusal
        assert result["messages"][-1].name == FINISH_TASK_NAME

    @pytest.mark.asyncio
    async def test_the_gate_has_no_count_of_its_own(self):
        """A run that keeps stopping in plain text is sent back every time; the runner bounds it."""
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[AIMessage(content=f"Reply {i}.") for i in range(6)])
        )
        config = {"configurable": {"thread_id": "gate-2"}, "recursion_limit": 9}

        with pytest.raises(GraphRecursionError):
            await graph.ainvoke({"messages": [HumanMessage(content="what is 2 + 2?")]}, config)

        state = await graph.aget_state(config)
        assert len(self._refusals(state.values)) >= 3

    @pytest.mark.asyncio
    async def test_an_agent_that_did_not_opt_in_is_never_gated(self):
        """require_finish_to_end=False (comms) must end on plain text; the gate is executor-only."""
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[AIMessage(content="Here you go.")]),
            require_finish_to_end=False,
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="say hi")]},
            config={"configurable": {"thread_id": "gate-3"}},
        )

        assert self._refusals(result) == []
        assert result["messages"][-1].content == "Here you go."

    @pytest.mark.asyncio
    async def test_finishing_a_briefed_run_without_deciding_is_nudged_once(self):
        """Seen live: a briefed run finished via finish_task with no playbook decision, since the gate only watched plain-text stops."""
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[self._finish(), self._finish()])
        )
        brief = f"run the task\n\n{TASK_WAKES_AGAIN_TAG}\n\n{PLAYBOOK_CHECK_TAG}\n..."

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=brief)]},
            config={"configurable": {"thread_id": "gate-finish-1"}},
        )

        nudges = [
            m.content
            for m in result["messages"]
            if isinstance(m, HumanMessage) and m.content == PLAYBOOK_DECISION_NUDGE_MESSAGE
        ]
        finishes = [
            m
            for m in result["messages"]
            if isinstance(m, ToolMessage) and m.name == FINISH_TASK_NAME
        ]
        assert nudges == [PLAYBOOK_DECISION_NUDGE_MESSAGE]
        assert len(finishes) == 2
        assert isinstance(result["messages"][-1], ToolMessage)

    @pytest.mark.asyncio
    async def test_finishing_an_unbriefed_run_ends_at_once(self):
        """No brief, no debt: finish_task still ends on the first call, or every completed run pays a nudge."""
        graph = self._compile_executor(BindableToolsFakeModel(responses=[self._finish()]))

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=_WAKES_AGAIN_TASK)]},
            config={"configurable": {"thread_id": "gate-finish-2"}},
        )

        assert [m for m in result["messages"] if isinstance(m, HumanMessage)] == [
            result["messages"][0]
        ]
        assert result["messages"][-1].name == FINISH_TASK_NAME

    @pytest.mark.asyncio
    async def test_a_finished_run_is_not_taxed(self):
        """Done work declared done must end on the first finish, not pay an extra call."""
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[self._finish("done", of_a_task=False)])
        )

        result = await graph.ainvoke(
            {"messages": self._worked_thread(), "todos": []},
            config={"configurable": {"thread_id": "gate-4"}},
        )

        assert self._refusals(result) == []
        assert result["messages"][-1].name == FINISH_TASK_NAME

    @pytest.mark.asyncio
    async def test_a_plain_text_stop_after_work_is_not_taxed(self):
        """A plain-text stop declares nothing, so only the work check applies to it."""
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[AIMessage(content="Finished.")])
        )

        result = await graph.ainvoke(
            {"messages": self._worked_thread(), "todos": []},
            config={"configurable": {"thread_id": "gate-5"}},
        )

        assert self._refusals(result) == []
        assert result["messages"][-1].content == "Finished."

    @pytest.mark.asyncio
    async def test_a_record_that_strands_a_task_is_sent_back(self):
        """A scheduled run spends the check that woke it; stopping without closing or re-checking is the forever-open task."""
        thread = [
            HumanMessage(content=f"Execute the scheduled task: ship it\n\n{TASK_REARM_BRIEF}"),
            AIMessage(content="", tool_calls=[{"name": "read", "args": {}, "id": "c1"}]),
            ToolMessage(content="canvas", tool_call_id="c1", name="read"),
        ]
        graph = self._compile_executor(BindableToolsFakeModel(responses=[self._finish("done")]))
        config = {"configurable": {"thread_id": "gate-asleep"}, "recursion_limit": 3}

        with pytest.raises(GraphRecursionError):
            await graph.ainvoke({"messages": thread, "todos": []}, config)

        state = await graph.aget_state(config)
        assert "nothing will look at it again" in self._refusals(state.values)[0]

    @pytest.mark.asyncio
    async def test_a_scheduled_run_that_sets_its_next_check_is_not_sent_back(self):
        thread = [
            HumanMessage(content=f"Execute the scheduled task: ship it\n\n{TASK_REARM_BRIEF}"),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "update_task",
                        "args": {"task_id": "t", "waits_on": "time", "check_again": "3d"},
                        "id": "c1",
                    }
                ],
            ),
            ToolMessage(content="Updated", tool_call_id="c1", name="update_task"),
        ]
        graph = self._compile_executor(BindableToolsFakeModel(responses=[self._finish()]))

        result = await graph.ainvoke(
            {"messages": thread, "todos": []},
            config={"configurable": {"thread_id": "no-gate-armed"}},
        )

        assert self._refusals(result) == []

    @pytest.mark.asyncio
    async def test_done_declared_with_no_work_is_refused_as_a_tool_error(self):
        """The run grading itself is the failure: done with nothing run goes back to the agent."""
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[self._finish("done"), self._finish()])
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=_WAKES_AGAIN_TASK)]},
            config={"configurable": {"thread_id": "gate-6"}},
        )

        [refused] = self._refusals(result)
        assert "done was declared but no work call succeeded" in refused
        assert result["messages"][-1].status == "success"

    @pytest.mark.asyncio
    async def test_a_finish_without_an_outcome_is_refused(self):
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[self._finish(None), self._finish()])
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content=_WAKES_AGAIN_TASK)]},
            config={"configurable": {"thread_id": "gate-7"}},
        )

        [refused] = self._refusals(result)
        assert "finish_task declared no valid outcome" in refused

    def test_the_sync_graph_path_is_gated_too(self):
        """Sync invoke uses the gate node's sync callable; an async-only wiring leaves dev/script callers unguarded."""
        graph = self._compile_executor(
            BindableToolsFakeModel(responses=[AIMessage(content="All done."), self._finish()])
        )

        result = graph.invoke(
            {"messages": [HumanMessage(content=_WAKES_AGAIN_TASK)]},
            config={"configurable": {"thread_id": "gate-sync"}},
        )

        assert len(self._refusals(result)) == 1

    @pytest.mark.asyncio
    async def test_the_gate_is_off_unless_an_agent_opts_in(self):
        """require_finish_to_end defaults to off, or every comms turn would hit the gate."""
        from langgraph.checkpoint.memory import MemorySaver

        builder = create_agent(
            llm=BindableToolsFakeModel(responses=[AIMessage(content="Here you go.")]),
            tool_registry=_build_minimal_registry(),
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool"],
            ),
            agent_config=AgentConfig(agent_name="comms_agent"),
        )
        graph = builder.compile(checkpointer=MemorySaver())

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="say hi")]},
            config={"configurable": {"thread_id": "gate-default"}},
        )

        assert self._refusals(result) == []

    @pytest.mark.asyncio
    async def test_the_agent_call_is_not_metered_twice(self):
        """LLMAccountingMiddleware already charges this call; metering it again double-books spend."""
        with patch(
            "app.override.langgraph_bigtool.create_agent.ainvoke_llm",
            new=AsyncMock(return_value=AIMessage(content="done")),
        ) as mock_invoke:
            graph = self._compile_executor(
                BindableToolsFakeModel(responses=[AIMessage(content="done")]),
                require_finish_to_end=False,
            )
            await graph.ainvoke(
                {"messages": [HumanMessage(content="hi")]},
                config={"configurable": {"thread_id": "meter-1"}},
            )

        assert mock_invoke.call_args.kwargs["options"].meter_auxiliary is False

    def test_the_nudge_node_is_a_declared_routing_destination(self):
        """An undeclared "nudge_continue" destination is a runtime error the moment the guard fires."""
        builder = create_agent(
            llm=_make_mock_llm(AIMessage(content="done")),
            tool_registry=_build_minimal_registry(),
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool"],
            ),
            hooks_config=HookConfig(require_finish_to_end=True),
            agent_config=AgentConfig(agent_name="executor_agent"),
        )

        assert "nudge_continue" in _get_agent_branch_ends(builder).values()


class TestRetrievedToolDiscoveryRendering:
    """select_tools turns a retrieve_tools call into the ToolMessage the model reads next.

    response_text is a block the retriever pre-renders so the listing reaches the
    model verbatim instead of being rebuilt from ids; untested before, so mutations
    there and in format_selected_tools survived.
    """

    @staticmethod
    def _retrieving_model() -> BindableToolsFakeModel:
        """Build a model that asks for tool discovery once, then answers."""
        return BindableToolsFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "retrieve_tools",
                            "args": {"query": "email"},
                            "id": "call_retrieve_1",
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Found them."),
            ]
        )

    def _compile(self, retrieve_coroutine):
        from langgraph.checkpoint.memory import MemorySaver
        from langgraph.store.memory import InMemoryStore

        # StructuredTool takes its name from the sync function, and the model's
        # call has to match it — the graph rejects anything not bound by name.
        def retrieve_tools(query: str) -> list[str]:
            """Retrieve tools matching the query."""
            raise AssertionError("the async graph path must use the coroutine")

        builder = create_agent(
            llm=self._retrieving_model(),
            tool_registry=_build_minimal_registry(),
            tools_config=ToolRetrievalConfig(
                retrieve_tools_function=retrieve_tools,
                retrieve_tools_coroutine=retrieve_coroutine,
            ),
            agent_config=AgentConfig(agent_name="executor_agent"),
        )
        return builder.compile(checkpointer=MemorySaver(), store=InMemoryStore())

    @staticmethod
    def _discovery_message(result) -> str:
        """Return the ToolMessage answering the retrieve_tools call."""
        replies = [
            m
            for m in result["messages"]
            if isinstance(m, ToolMessage) and m.tool_call_id == "call_retrieve_1"
        ]
        assert len(replies) == 1
        content = replies[0].content
        assert isinstance(content, str)
        return content

    @pytest.mark.asyncio
    async def test_a_prerendered_discovery_block_reaches_the_model_verbatim(self):
        """The retriever pre-renders the listing (icons, grouping, blurbs); dropping it leaves a bare id list."""

        async def _retrieve(query: str) -> dict:
            """Retrieve tools matching the query."""
            return {
                "tools_to_bind": ["dummy_tool"],
                "response": ["dummy_tool"],
                "response_text": "## Email tools\n- dummy_tool — does the thing",
            }

        graph = self._compile(_retrieve)

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="find me email tools")]},
            config={"configurable": {"thread_id": "retr-1", "user_id": "user-1"}},
        )

        assert self._discovery_message(result) == "## Email tools\n- dummy_tool — does the thing"

    @pytest.mark.asyncio
    async def test_an_empty_prerendered_block_falls_back_to_the_built_listing(self):
        """An empty string is not a rendering; it must not replace the listing with nothing."""

        async def _retrieve(query: str) -> dict:
            """Retrieve tools matching the query."""
            return {
                "tools_to_bind": ["dummy_tool"],
                "response": ["dummy_tool"],
                "response_text": "",
            }

        graph = self._compile(_retrieve)

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="find me email tools")]},
            config={"configurable": {"thread_id": "retr-2", "user_id": "user-1"}},
        )

        assert "dummy_tool" in self._discovery_message(result)

    def test_the_sync_graph_path_renders_the_prerendered_block_too(self):
        """select_tools (sync twin of aselect_tools) must assemble the same ToolMessage, or callers split."""
        from langgraph.checkpoint.memory import MemorySaver
        from langgraph.store.memory import InMemoryStore

        def retrieve_tools(query: str) -> RetrieveToolsResult:
            """Retrieve tools matching the query."""
            return {
                "tools_to_bind": ["dummy_tool"],
                "response": ["dummy_tool"],
                "response_text": "## Email tools\n- dummy_tool — does the thing",
            }

        builder = create_agent(
            llm=self._retrieving_model(),
            tool_registry=_build_minimal_registry(),
            tools_config=ToolRetrievalConfig(retrieve_tools_function=retrieve_tools),
            agent_config=AgentConfig(agent_name="executor_agent"),
        )
        graph = builder.compile(checkpointer=MemorySaver(), store=InMemoryStore())

        result = graph.invoke(
            {"messages": [HumanMessage(content="find me email tools")]},
            config={"configurable": {"thread_id": "retr-sync", "user_id": "user-1"}},
        )

        assert self._discovery_message(result) == "## Email tools\n- dummy_tool — does the thing"

    def test_the_sync_path_falls_back_when_the_block_is_empty(self):
        from langgraph.checkpoint.memory import MemorySaver
        from langgraph.store.memory import InMemoryStore

        def retrieve_tools(query: str) -> RetrieveToolsResult:
            """Retrieve tools matching the query."""
            return {
                "tools_to_bind": ["dummy_tool"],
                "response": ["dummy_tool"],
                "response_text": "",
            }

        builder = create_agent(
            llm=self._retrieving_model(),
            tool_registry=_build_minimal_registry(),
            tools_config=ToolRetrievalConfig(retrieve_tools_function=retrieve_tools),
            agent_config=AgentConfig(agent_name="executor_agent"),
        )
        graph = builder.compile(checkpointer=MemorySaver(), store=InMemoryStore())

        result = graph.invoke(
            {"messages": [HumanMessage(content="find me email tools")]},
            config={"configurable": {"thread_id": "retr-sync-2", "user_id": "user-1"}},
        )

        assert "dummy_tool" in self._discovery_message(result)

    @pytest.mark.asyncio
    async def test_a_non_string_prerendered_block_fails_loud(self):
        """A retriever whose response_text is not a string is a broken retriever, not a shape to paper over."""

        async def _retrieve(query: str) -> dict:
            """Retrieve tools matching the query."""
            return {
                "tools_to_bind": ["dummy_tool"],
                "response": ["dummy_tool"],
                "response_text": unchecked({"unexpected": "shape"}),
            }

        graph = self._compile(_retrieve)

        with pytest.raises(ValidationError, match="response_text"):
            await graph.ainvoke(
                {"messages": [HumanMessage(content="find me email tools")]},
                config={"configurable": {"thread_id": "retr-4", "user_id": "user-1"}},
            )

    def test_the_sync_path_also_fails_loud_on_a_non_string_block(self):
        from langgraph.checkpoint.memory import MemorySaver
        from langgraph.store.memory import InMemoryStore

        def retrieve_tools(query: str) -> RetrieveToolsResult:
            """Retrieve tools matching the query."""
            return {
                "tools_to_bind": ["dummy_tool"],
                "response": ["dummy_tool"],
                "response_text": unchecked({"unexpected": "shape"}),
            }

        builder = create_agent(
            llm=self._retrieving_model(),
            tool_registry=_build_minimal_registry(),
            tools_config=ToolRetrievalConfig(retrieve_tools_function=retrieve_tools),
            agent_config=AgentConfig(agent_name="executor_agent"),
        )
        graph = builder.compile(checkpointer=MemorySaver(), store=InMemoryStore())

        with pytest.raises(ValidationError, match="response_text"):
            graph.invoke(
                {"messages": [HumanMessage(content="find me email tools")]},
                config={"configurable": {"thread_id": "retr-sync-3", "user_id": "user-1"}},
            )

    @pytest.mark.asyncio
    async def test_a_retriever_returning_a_plain_list_still_renders(self):
        """The legacy shape: no dict, no pre-rendered text, just ids."""

        async def _retrieve(query: str) -> list[str]:
            """Retrieve tools matching the query."""
            return ["dummy_tool"]

        graph = self._compile(_retrieve)

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="find me email tools")]},
            config={"configurable": {"thread_id": "retr-3", "user_id": "user-1"}},
        )

        assert "dummy_tool" in self._discovery_message(result)
