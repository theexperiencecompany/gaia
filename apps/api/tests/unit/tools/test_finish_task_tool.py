"""Behavior tests for app.agents.tools.finish_task_tool: the two ways a run hands its result over."""

from typing import Any

from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ValidationError
import pytest

from app.agents.tools.finish_task_tool import finish_run, finish_task
from app.constants.agents import OutcomeState
from app.constants.general import FINISH_TASK_NAME


def _parameters(tool: BaseTool) -> dict[str, Any]:
    return convert_to_openai_tool(tool)["function"]["parameters"]


@pytest.mark.parametrize("finish", [finish_task, finish_run])
@pytest.mark.parametrize("result", ["The full deliverable data.", "line 1\nline 2\n- item", ""])
async def test_the_result_is_returned_verbatim_under_the_name_the_router_reads(
    finish: BaseTool, result: str
) -> None:
    assert finish.name == FINISH_TASK_NAME
    assert await finish.ainvoke({"result": result, "outcome": "done"}) == result


async def test_what_the_run_declares_beside_it_leaves_the_result_as_given() -> None:
    declared = {"result": "Nothing is new.", "outcome": "schedule", "nothing_for_user": True}

    assert await finish_run.ainvoke(declared) == "Nothing is new."


def test_the_executor_is_required_to_say_how_its_run_left_the_request() -> None:
    schema = _parameters(finish_run)

    assert schema["required"] == ["result", "outcome"]
    assert schema["properties"]["outcome"]["enum"] == [state.value for state in OutcomeState]


def test_the_executor_is_told_a_run_has_something_for_the_user_unless_it_says_not() -> None:
    assert finish_run.args["nothing_for_user"]["default"] is False


async def test_the_executors_finish_refuses_a_call_with_no_outcome() -> None:
    with pytest.raises(ValidationError, match="outcome"):
        await finish_run.ainvoke({"result": "Done."})


async def test_a_subagent_is_asked_for_its_result_alone() -> None:
    """Nothing reads a subagent's outcome, so it is never asked for one, nor refused without it."""
    assert _parameters(finish_task)["required"] == ["result"]
    assert set(finish_task.args) == {"result"}
    assert await finish_task.ainvoke({"result": "Found 3 invoices."}) == "Found 3 invoices."
