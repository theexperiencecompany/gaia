"""E2E tests wiring the real plan_steps/update_steps tools into a compiled GAIA graph, with a fake LLM and in-memory store/checkpointer."""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
import pytest

from app.agents.tools.step_tools import STEP_TOOL_NAMES, create_step_tools
from tests.e2e._harness.graph_run import RecordingFakeModel
from tests.e2e.conftest import build_gaia_test_graph
from tests.helpers import BindableToolsFakeModel


def _find_tool_message(messages: list, tool_call_id: str) -> ToolMessage:
    for msg in messages:
        if isinstance(msg, ToolMessage) and msg.tool_call_id == tool_call_id:
            return msg
    raise AssertionError(f"No ToolMessage for tool_call_id {tool_call_id!r} in {messages}")


@pytest.mark.e2e
class TestStepTools:
    """E2E tests for the real GAIA todo tools wired into a compiled agent graph."""

    async def test_plan_steps_tool_updates_todos_state(
        self, thread_config, in_memory_store, memory_saver
    ):
        """plan_steps must update graph state's 'todos' channel via Command(update=...), using InjectedState('todos')."""
        todo_tools = create_step_tools(source="test")
        tool_registry = {t.name: t for t in todo_tools}

        fake_llm = BindableToolsFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_plan_001",
                            "name": "plan_steps",
                            "args": {
                                "steps": [
                                    {"content": "Research the topic"},
                                    {"content": "Write the report"},
                                    {"content": "Review and publish"},
                                ]
                            },
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="I've planned 3 tasks for you."),
            ]
        )

        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry=tool_registry,
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="Plan my research project")]},
            config=thread_config,
        )

        # The 'todos' channel should be populated by the real plan_steps tool
        todos = result.get("todos", [])
        assert len(todos) == 3, (
            f"plan_steps must create 3 todos in state, got {len(todos)}. "
            "This confirms the real create_step_tools() is wired into the graph."
        )
        todo_contents = [t["content"] for t in todos]
        assert "Research the topic" in todo_contents
        assert "Write the report" in todo_contents
        assert "Review and publish" in todo_contents

    async def test_plan_steps_sets_first_task_in_progress(
        self, thread_config, in_memory_store, memory_saver
    ):
        """plan_steps must set the first task to 'in_progress' and rest to 'pending'."""
        todo_tools = create_step_tools(source="test")
        tool_registry = {t.name: t for t in todo_tools}

        fake_llm = BindableToolsFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_plan_002",
                            "name": "plan_steps",
                            "args": {
                                "steps": [
                                    {"content": "Step one"},
                                    {"content": "Step two"},
                                ]
                            },
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Tasks planned."),
            ]
        )

        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry=tool_registry,
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="Plan two steps")]},
            config=thread_config,
        )

        todos = result.get("todos", [])
        assert len(todos) == 2
        assert todos[0]["status"] == "in_progress", "plan_steps must set first task to in_progress"
        assert todos[1]["status"] == "pending", "plan_steps must set subsequent tasks to pending"

    async def test_a_new_step_is_appended_to_todos(
        self, thread_config, in_memory_store, memory_saver
    ):
        """update_steps appends to existing todos: plan_steps creates one, update_steps adds a second, expect two total."""
        todo_tools = create_step_tools(source="test")
        tool_registry = {t.name: t for t in todo_tools}

        fake_llm = BindableToolsFakeModel(
            responses=[
                # Turn 1: plan one task
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_plan_add_001",
                            "name": "plan_steps",
                            "args": {"steps": [{"content": "Initial task"}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                # Turn 2: add another task via update_steps
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_add_001",
                            "name": "update_steps",
                            "args": {"updates": [{"content": "Bonus task discovered later"}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Added the extra task."),
            ]
        )

        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry=tool_registry,
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="Plan then add a task")]},
            config=thread_config,
        )

        todos = result.get("todos", [])
        assert len(todos) == 2, (
            f"Expected 2 todos after plan_steps + update_steps, got {len(todos)}"
        )
        todo_contents = [t["content"] for t in todos]
        assert "Initial task" in todo_contents
        assert "Bonus task discovered later" in todo_contents

    async def test_a_step_is_marked_by_its_id(self, thread_config, in_memory_store, memory_saver):
        """update_steps must update status by ID; uses one graph/thread across both turns so checkpoint continuity is actually exercised."""
        todo_tools = create_step_tools(source="test")
        tool_registry = {t.name: t for t in todo_tools}

        # BindableToolsFakeModel cycles through a fixed response list, so all four
        # responses are supplied up front with a sentinel step_id patched in after Turn 1.
        SENTINEL_ID = "SENTINEL"

        fake_llm = BindableToolsFakeModel(
            responses=[
                # Turn 1 — plan one task
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_plan_mark",
                            "name": "plan_steps",
                            "args": {"steps": [{"content": "Task to be completed"}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Task planned."),
                # Turn 2 — mark task completed via update_steps (step_id filled in below)
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_mark_001",
                            "name": "update_steps",
                            "args": {"updates": [{"step_id": SENTINEL_ID, "status": "completed"}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Task marked as completed."),
            ]
        )

        # Single graph, single MemorySaver — both turns share state via thread_id.
        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry=tool_registry,
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        # Turn 1: plan a task and capture the generated ID from checkpointed state.
        result_turn1 = await graph.ainvoke(
            {"messages": [HumanMessage(content="Plan a task")]},
            config=thread_config,
        )
        todos_after_plan = result_turn1.get("todos", [])
        assert len(todos_after_plan) == 1, (
            f"Turn 1 must produce exactly 1 todo, got {len(todos_after_plan)}"
        )
        step_id = todos_after_plan[0]["id"]

        # Patch the sentinel so the pre-programmed Turn-2 tool call uses the real ID.
        turn2_ai = fake_llm.responses[2]
        assert isinstance(turn2_ai, AIMessage)
        turn2_ai.tool_calls[0]["args"]["updates"][0]["step_id"] = step_id

        # Turn 2: same graph, same thread — update_steps reads todos from checkpoint.
        result_turn2 = await graph.ainvoke(
            {"messages": [HumanMessage(content="Mark the task done")]},
            config=thread_config,
        )
        todos_after_mark = result_turn2.get("todos", [])
        assert len(todos_after_mark) >= 1, "Turn 2 must preserve at least one todo in state"
        completed = [t for t in todos_after_mark if t["id"] == step_id]
        assert len(completed) == 1, (
            f"Todo with id {step_id!r} must still be present after update_steps"
        )
        assert completed[0]["status"] == "completed", (
            f"update_steps must update status to 'completed', got '{completed[0]['status']}'"
        )

    async def test_update_steps_surfaces_error_for_unknown_step_id(
        self, thread_config, in_memory_store, memory_saver
    ):
        """update_steps must fail loud on an unknown step_id — silently succeeding would let the model believe untracked work is done."""
        todo_tools = create_step_tools(source="test")
        tool_registry = {t.name: t for t in todo_tools}

        fake_llm = BindableToolsFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_plan_unknown",
                            "name": "plan_steps",
                            "args": {"steps": [{"content": "Real task"}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Task planned."),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_update_unknown",
                            "name": "update_steps",
                            "args": {"updates": [{"step_id": "deadbeef", "status": "completed"}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Acknowledged."),
            ]
        )

        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry=tool_registry,
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        result_turn1 = await graph.ainvoke(
            {"messages": [HumanMessage(content="Plan a task")]},
            config=thread_config,
        )
        real_id = result_turn1["todos"][0]["id"]
        assert real_id != "deadbeef"

        result_turn2 = await graph.ainvoke(
            {"messages": [HumanMessage(content="Mark deadbeef done")]},
            config=thread_config,
        )

        tool_msg = _find_tool_message(result_turn2["messages"], "call_update_unknown")
        assert tool_msg.status == "error", (
            "update_steps must report an unknown step_id as a tool error, not success. "
            f"Got status={tool_msg.status!r} content={tool_msg.content!r}"
        )
        assert "deadbeef" in tool_msg.content, (
            f"The error must name the rejected step_id so the model can correct itself. "
            f"Got: {tool_msg.content!r}"
        )

        todos = result_turn2["todos"]
        assert len(todos) == 1
        assert todos[0]["status"] == "in_progress", (
            "A rejected update must leave existing todo state untouched"
        )

    async def test_update_steps_rejects_whole_batch_when_one_entry_is_invalid(
        self, thread_config, in_memory_store, memory_saver
    ):
        """An invalid entry must fail the whole batch — partial application would double-apply the valid entry when the model retries."""
        todo_tools = create_step_tools(source="test")
        tool_registry = {t.name: t for t in todo_tools}

        SENTINEL_ID = "SENTINEL"

        fake_llm = BindableToolsFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_plan_batch",
                            "name": "plan_steps",
                            "args": {"steps": [{"content": "First task"}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Task planned."),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_update_batch",
                            "name": "update_steps",
                            "args": {
                                "updates": [
                                    {"step_id": SENTINEL_ID, "status": "completed"},
                                    {"content": "Discovered task"},
                                    {"step_id": "nosuchid", "status": "in_progress"},
                                ]
                            },
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Acknowledged."),
            ]
        )

        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry=tool_registry,
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        result_turn1 = await graph.ainvoke(
            {"messages": [HumanMessage(content="Plan a task")]},
            config=thread_config,
        )
        real_id = result_turn1["todos"][0]["id"]
        third = fake_llm.responses[2]
        assert isinstance(third, AIMessage)
        third.tool_calls[0]["args"]["updates"][0]["step_id"] = real_id

        result_turn2 = await graph.ainvoke(
            {"messages": [HumanMessage(content="Update the batch")]},
            config=thread_config,
        )

        tool_msg = _find_tool_message(result_turn2["messages"], "call_update_batch")
        assert tool_msg.status == "error", (
            f"A batch with an invalid entry must be reported as an error. "
            f"Got status={tool_msg.status!r} content={tool_msg.content!r}"
        )

        todos = result_turn2["todos"]
        contents = [t["content"] for t in todos]
        assert "Discovered task" not in contents, (
            "The valid addition must not be applied when a sibling entry is invalid — "
            f"got todos {contents}"
        )
        assert len(todos) == 1
        assert todos[0]["status"] == "in_progress", (
            "The valid status change must not be applied when a sibling entry is invalid"
        )

    async def test_update_steps_rejects_step_id_without_status(
        self, thread_config, in_memory_store, memory_saver
    ):
        """A step_id with no status is not an update — it must not pass silently."""
        todo_tools = create_step_tools(source="test")
        tool_registry = {t.name: t for t in todo_tools}

        SENTINEL_ID = "SENTINEL"

        fake_llm = BindableToolsFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_plan_nostatus",
                            "name": "plan_steps",
                            "args": {"steps": [{"content": "Only task"}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Task planned."),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_update_nostatus",
                            "name": "update_steps",
                            "args": {"updates": [{"step_id": SENTINEL_ID}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Acknowledged."),
            ]
        )

        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry=tool_registry,
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        result_turn1 = await graph.ainvoke(
            {"messages": [HumanMessage(content="Plan a task")]},
            config=thread_config,
        )
        real_id = result_turn1["todos"][0]["id"]
        third = fake_llm.responses[2]
        assert isinstance(third, AIMessage)
        third.tool_calls[0]["args"]["updates"][0]["step_id"] = real_id

        result_turn2 = await graph.ainvoke(
            {"messages": [HumanMessage(content="Touch the task")]},
            config=thread_config,
        )

        tool_msg = _find_tool_message(result_turn2["messages"], "call_update_nostatus")
        assert tool_msg.status == "error", (
            f"step_id without a status must be rejected. "
            f"Got status={tool_msg.status!r} content={tool_msg.content!r}"
        )
        assert result_turn2["todos"][0]["status"] == "in_progress"

    async def test_update_steps_rejects_empty_updates_list(
        self, thread_config, in_memory_store, memory_saver
    ):
        """An empty batch changes nothing, so it must not be reported as an update."""
        todo_tools = create_step_tools(source="test")
        tool_registry = {t.name: t for t in todo_tools}

        fake_llm = BindableToolsFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_update_empty",
                            "name": "update_steps",
                            "args": {"updates": []},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Acknowledged."),
            ]
        )

        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry=tool_registry,
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        result = await graph.ainvoke(
            {"messages": [HumanMessage(content="Update nothing")]},
            config=thread_config,
        )

        tool_msg = _find_tool_message(result["messages"], "call_update_empty")
        assert tool_msg.status == "error", (
            f"An empty updates list must be rejected rather than reported as a change. "
            f"Got status={tool_msg.status!r} content={tool_msg.content!r}"
        )

    async def test_todo_tool_names_match_registry_constants(self):
        """STEP_TOOL_NAMES (used by middleware to detect todo tools) must match the names create_step_tools() actually creates."""
        todo_tools = create_step_tools(source="test")
        created_names = {t.name for t in todo_tools}
        assert created_names == STEP_TOOL_NAMES, (
            f"Tool names from create_step_tools() {created_names} do not match "
            f"STEP_TOOL_NAMES constant {STEP_TOOL_NAMES}. "
            "Update STEP_TOOL_NAMES in todo_tools.py."
        )

    async def test_the_plan_reaches_the_next_call_as_the_plan_steps_result(
        self, thread_config, in_memory_store, memory_saver
    ):
        """The plan rides the thread as plan_steps' result, not a per-call system message."""
        fake_llm = RecordingFakeModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_plan_ctx",
                            "name": "plan_steps",
                            "args": {"steps": [{"content": "Write the report"}]},
                            "type": "tool_call",
                        }
                    ],
                ),
                AIMessage(content="Done."),
            ]
        )
        todo_tools = create_step_tools(source="test")
        graph = build_gaia_test_graph(
            fake_llm=fake_llm,
            tool_registry={t.name: t for t in todo_tools},
            checkpointer=memory_saver,
            store=in_memory_store,
        )

        result = await graph.ainvoke(
            {
                "messages": [
                    SystemMessage(content="You are a helpful assistant."),
                    HumanMessage(content="Do the work"),
                ],
            },
            config=thread_config,
        )

        [todo] = result["todos"]
        first_call, second_call = fake_llm.prompts
        assert second_call[: len(first_call)] == first_call, (
            "The second request must begin with the first, byte for byte"
        )
        plan_result = _find_tool_message(second_call, "call_plan_ctx")
        assert "## Your steps" in str(plan_result.content)
        assert f"({todo['id']}) Write the report" in str(plan_result.content)
        system_text = "\n".join(str(m.content) for m in second_call if isinstance(m, SystemMessage))
        assert "Write the report" not in system_text, (
            f"The plan must not be injected as a system message. Got: {system_text!r}"
        )
