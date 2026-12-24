"""plan_steps / update_steps: the plan streamed to the UI and the rendered plan handed back to the model."""

from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool
import pytest

from app.agents.tools.step_tools import create_step_tools

pytestmark = pytest.mark.unit

WRITER = "app.agents.tools.step_tools.current_stream_writer"


async def _plan(contents: list[str]) -> tuple[dict, MagicMock]:
    plan_steps = create_step_tools(source="mcp-42", source_label="Linear")[0]
    assert isinstance(plan_steps, StructuredTool) and plan_steps.coroutine is not None
    writer = MagicMock()
    with patch(WRITER, return_value=writer):
        command = await plan_steps.coroutine(
            steps=[{"content": content} for content in contents], tool_call_id="call-1"
        )
    return command.update, writer


async def test_a_plan_is_streamed_and_starts_on_its_first_step() -> None:
    update, writer = await _plan(["Draft the brief", "Send it"])

    todos = update["todos"]
    assert [(t["content"], t["status"]) for t in todos] == [
        ("Draft the brief", "in_progress"),
        ("Send it", "pending"),
    ]
    writer.assert_called_once_with(
        {
            "todo_progress": {
                "todos": [
                    {"id": t["id"], "content": t["content"], "status": t["status"]} for t in todos
                ],
                "source": "mcp-42",
                "integration_name": "Linear",
            }
        }
    )
    (message,) = update["messages"]
    assert isinstance(message, ToolMessage)
    assert message.name == "plan_steps"
    first, second = (t["id"] for t in todos)
    assert message.content == (
        "Planned 2 steps. Starting: Draft the brief\n\n"
        "## Your steps\n"
        f"[\u2192] 1. ({first}) Draft the brief\n"
        f"[ ] 2. ({second}) Send it"
    )


async def test_a_plan_from_a_source_with_no_display_name_streams_no_integration_name() -> None:
    plan_steps = create_step_tools()[0]
    assert isinstance(plan_steps, StructuredTool) and plan_steps.coroutine is not None
    writer = MagicMock()
    with patch(WRITER, return_value=writer):
        await plan_steps.coroutine(steps=[{"content": "Draft"}], tool_call_id="call-1")

    (frame,) = writer.call_args.args
    assert "integration_name" not in frame["todo_progress"]
    assert frame["todo_progress"]["source"] == "executor"


async def test_an_empty_plan_says_it_starts_on_nothing() -> None:
    update, _ = await _plan([])

    assert update["messages"][0].content == "Planned 0 steps. Starting: none"


async def test_an_update_moves_a_step_and_adds_a_new_one() -> None:
    update_steps = create_step_tools()[1]
    assert isinstance(update_steps, StructuredTool) and update_steps.coroutine is not None
    todos = [
        {"id": "t1", "content": "Draft", "status": "in_progress", "created_at": "2026-01-01"},
    ]
    with patch(WRITER, return_value=MagicMock()):
        command = await update_steps.coroutine(
            updates=[{"step_id": "t1", "status": "completed"}, {"content": "Send it"}],
            tool_call_id="call-2",
            todos=todos,
        )

    updated = command.update["todos"]
    assert [(t["content"], t["status"]) for t in updated] == [
        ("Draft", "completed"),
        ("Send it", "pending"),
    ]
    added_id = updated[1]["id"]
    assert command.update["messages"][0].content == (
        "Updated steps: t1→completed; added: Send it\n\n"
        "## Your steps\n"
        "[\u2713] 1. (t1) Draft\n"
        f"[ ] 2. ({added_id}) Send it"
    )
    assert todos[0]["status"] == "in_progress"


async def test_an_update_naming_an_unknown_step_lists_the_real_ids() -> None:
    update_steps = create_step_tools()[1]
    assert isinstance(update_steps, StructuredTool) and update_steps.coroutine is not None
    todos = [{"id": "t1", "content": "Draft", "status": "pending", "created_at": "2026-01-01"}]

    command = await update_steps.coroutine(
        updates=[{"step_id": "t9", "status": "completed"}], tool_call_id="call-3", todos=todos
    )

    assert command.update["messages"][0].content.endswith("Current step ids: t1")


async def _update(updates: list[dict[str, str]], todos: list[dict[str, str]]) -> dict:
    update_steps = create_step_tools()[1]
    assert isinstance(update_steps, StructuredTool) and update_steps.coroutine is not None
    with patch(WRITER, return_value=MagicMock()):
        command = await update_steps.coroutine(updates=updates, tool_call_id="c", todos=todos)
    return command.update


async def test_a_batch_that_cannot_apply_names_every_problem_and_applies_nothing() -> None:
    todos = [{"id": "t1", "content": "Draft", "status": "pending", "created_at": "2026-01-01"}]

    update = await _update([{"step_id": "t1"}, {"status": "completed"}], todos)

    assert "todos" not in update
    assert update["messages"][0].content == (
        "Updated nothing: step 't1' was given no status to apply; an entry had neither a "
        "step_id to update nor content to add. Nothing in this batch was applied; fix the "
        "entry and resend the whole batch. Current step ids: t1"
    )


async def test_an_empty_batch_is_refused() -> None:
    update = await _update([], [])

    assert update["messages"][0].content.startswith("Updated nothing: the updates list was empty.")
    assert update["messages"][0].name == "update_steps"


async def test_added_steps_start_pending_with_a_short_id_and_a_utc_timestamp() -> None:
    update = await _update([{"content": "A"}, {"content": "B", "status": "completed"}], [])

    added = update["todos"]
    assert [(t["content"], t["status"]) for t in added] == [("A", "pending"), ("B", "pending")]
    assert all(len(t["id"]) == 8 and t["id"] != "None" for t in added)
    assert added[0]["id"] != added[1]["id"]
    assert all(datetime.fromisoformat(t["created_at"]).utcoffset() == timedelta(0) for t in added)
    assert update["messages"][0].content.startswith("Updated steps: added: A, B\n\n")
    assert update["messages"][0].name == "update_steps"


async def test_a_completed_step_keeps_the_id_of_what_it_made_through_the_plan() -> None:
    """The plan is the run's record of its work; a fold restates it, so the ids must be in it."""
    todos = [{"id": "t1", "content": "Draft", "status": "in_progress", "created_at": "2026-01-01"}]

    update = await _update([{"step_id": "t1", "status": "completed", "produced": "r-81f2"}], todos)

    assert update["todos"][0]["produced"] == "r-81f2"
    assert update["messages"][0].content.endswith("[✓] 1. (t1) Draft (produced: r-81f2)")


async def test_a_step_completed_with_nothing_made_records_nothing() -> None:
    todos = [{"id": "t1", "content": "Draft", "status": "in_progress", "created_at": "2026-01-01"}]

    update = await _update([{"step_id": "t1", "status": "completed"}], todos)

    assert "produced" not in update["todos"][0]
    assert update["messages"][0].content.endswith("[✓] 1. (t1) Draft")
