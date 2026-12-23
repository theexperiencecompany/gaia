"""Behavior tests for app.agents.tools.finish_task_tool.

The tool is the subagent's terminal handoff: it must echo the result verbatim
and its name must match FINISH_TASK_NAME (the invariant the import-time assert
guards).
"""

from langchain_core.utils.function_calling import convert_to_openai_tool

from app.agents.tools.finish_task_tool import finish_executor_run, finish_task
from app.constants.general import FINISH_TASK_NAME


class TestFinishTask:
    async def test_name_matches_the_routing_constant(self) -> None:
        assert finish_task.name == FINISH_TASK_NAME

    async def test_result_is_returned_verbatim(self) -> None:
        result = await finish_task.ainvoke({"result": "The full deliverable data."})
        assert result == "The full deliverable data."

    async def test_multi_line_results_are_untouched(self) -> None:
        result = await finish_task.ainvoke({"result": "line 1\nline 2\n- item"})
        assert result == "line 1\nline 2\n- item"

    async def test_empty_result_is_returned_as_is(self) -> None:
        assert await finish_task.ainvoke({"result": ""}) == ""

    async def test_a_subagent_only_returns_its_result(self) -> None:
        """What becomes of the user's request is the executor's to say, so a spawn pays for no more words."""
        assert list(finish_task.args) == ["result"]


class TestFinishExecutorRun:
    async def test_it_is_the_same_call_to_the_graph(self) -> None:
        assert finish_executor_run.name == FINISH_TASK_NAME
        assert finish_executor_run.description == finish_task.description

    async def test_what_the_run_declares_beside_it_leaves_the_result_as_given(self) -> None:
        result = await finish_executor_run.ainvoke(
            {
                "result": "Nothing is new.",
                "outcome": "schedule",
                "nothing_for_user": True,
                "record": {"log": "Looked", "now_true": "Nothing new."},
            }
        )
        assert result == "Nothing is new."

    async def test_the_model_is_told_what_it_may_leave_out(self) -> None:
        schema = convert_to_openai_tool(finish_executor_run)["function"]["parameters"]
        assert schema["properties"]["nothing_for_user"]["default"] is False
        assert schema["required"] == ["result"]
        [record, _null] = schema["properties"]["record"]["anyOf"]
        assert record["required"] == ["log", "now_true"]
