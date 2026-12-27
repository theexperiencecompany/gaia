"""Drive the real compiled executor graph, with only the model faked.

Until now the executor was tested two ways, neither of which runs it: test_graph_builder.py mocks
create_agent and asserts the kwargs it was called with, and test_real_executor_agent.py compiles a
graph but never executes a tool. So the tier that owns every tool in the product had no test that
a tool call changes anything.

The assertions here are about the graph's own contracts: which tools it will run without
retrieval, what a tool call does to the todos channel, how the plan reaches the model, and how the
run terminates.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import replace
import logging
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage, AnyMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.errors import GraphRecursionError
from pydantic import PrivateAttr
import pytest

from app.agents.core.background import executor_runner
from app.agents.core.background.executor_runner import _ExecutorResult
from app.agents.core.background.session import ExecutorRun, RunKind
from app.agents.core.graph_builder.build_graph import executor_tool_dict
from app.agents.core.outcome_review import review_outcome
from app.agents.core.subagents.subagent_runner import SubagentExecutionContext
from app.agents.middleware import hil_approval
from app.agents.prompts import task_run_prompts
from app.agents.tools import manual_tool
from app.agents.tools.core.registry import get_tool_registry, init_tool_registry
from app.agents.tools.task_items import NewTask
from app.constants.general import ASK_USER_TOOL_NAME, EXECUTOR_INTEGRATION_ID
from app.constants.hil import HIL_STATUS_KWARG
from app.constants.llm import (
    EXECUTOR_SEGMENT_STEPS,
    LOOP_GUARD_CYCLE_REPEATS,
    LOOP_GUARD_REUSED_NOTE,
    LOOP_GUARD_STOP_REPEAT,
)
from app.core.lazy_loader import providers
from app.db.redis import redis_cache
from app.models.user_models import AuthenticatedUser
from app.override.langgraph_bigtool.create_agent import FINISH_AFTER_ACTIONS_NODE
from tests.e2e._harness.graph_run import (
    AGENT_NODE,
    FINISH_NODE,
    NUDGE_NODE,
    REJECT_NODE,
    TOOLS_NODE,
    GraphRun,
    StreamingScriptedModel,
    ToolCall,
    asked,
    call,
    executor_graph,
    finished,
    run_graph,
    streaming_model,
)

pytestmark = pytest.mark.e2e

#: A brief whose todo wakes GAIA again on its own, so a schedule finish needs no work this run.
_WAKES_AGAIN = f"Execute the scheduled task: wrap up\n\n{task_run_prompts.TASK_WAKES_AGAIN_BRIEF}"
#: What a run of a task leaves the next one.
_RECORD = {"log": "Reminded them", "now_true": "Reminded today."}


def plan(*contents: str, plan_id: str = "p1") -> ToolCall:
    return call("plan_steps", {"steps": [{"content": c} for c in contents]}, plan_id)


async def _saves(**given: list[NewTask]) -> str:
    return f"Saved to-do t-7: {given['tasks'][0].title}"


async def _is_full(**_given: object) -> str:
    return "Error: that list is full"


def _save(title: str, call_id: str, **more: object) -> ToolCall:
    return call("create_tasks", {"tasks": [{"title": title, "who": "user"}], **more}, call_id)


@asynccontextmanager
async def acting(
    does: Callable[..., Awaitable[str]], name: str = "create_tasks"
) -> AsyncGenerator[None]:
    """Make a to-do tool do this instead of writing to a database."""
    if not providers.is_initialized("tool_registry"):
        init_tool_registry()
    tool = executor_tool_dict(await get_tool_registry())[name]
    with patch.object(tool, "coroutine", does):
        yield


@pytest.fixture
def gate_clears() -> Iterator[None]:
    with patch.object(hil_approval, "decide_tool_call", AsyncMock(return_value=None)):
        yield


@pytest.mark.usefixtures("gate_clears")
class TestARunEndsWithItsLastActions:
    """The last action used to cost a whole model step more, only to say it was done."""

    @staticmethod
    async def _run(does: Callable[..., Awaitable[str]], *titles: str) -> GraphRun:
        saves = [_save(title, f"s{n}") for n, title in enumerate(titles)]
        script = [
            [*saves, call("finish_task", {"result": "Added.", "outcome": "done"}, "f1")],
            asked("Which list?"),
            "unreachable",
        ]
        async with acting(does), executor_graph(script) as graph:
            return await run_graph(graph, "add milk and eggs to my list")

    async def test_the_result_of_that_step_carries_what_the_actions_returned(self):
        run = await self._run(_saves, "milk", "eggs")

        assert run.results_from(FINISH_AFTER_ACTIONS_NODE) == [
            "Added.\n\nWhat the last actions returned:\n"
            "- create_tasks: Saved to-do t-7: milk\n- create_tasks: Saved to-do t-7: eggs"
        ]
        assert run.nodes().count(AGENT_NODE) == 1

    async def test_an_action_that_says_it_is_the_last_ends_the_run(self):
        last = {"then": "finish", "ends_run_with": "Added milk."}
        script = [
            _save("milk", "s1", **last),
            "unreachable",
        ]
        async with acting(_saves), executor_graph(script) as graph:
            run = await run_graph(graph, "add milk to my list")

        assert run.results_from(FINISH_AFTER_ACTIONS_NODE) == [
            "Added milk.\n\nWhat the last actions returned:\n- create_tasks: Saved to-do t-7: milk"
        ]
        assert run.nodes().count(AGENT_NODE) == 1
        assert run.final_text() == ""

    async def test_a_failed_action_beside_it_sends_the_run_back(self):
        run = await self._run(_is_full, "milk")

        (refused,) = run.results_from(FINISH_AFTER_ACTIONS_NODE)
        assert "create_tasks, called beside finish_task, failed" in refused
        assert run.nodes().count(AGENT_NODE) == 2

    async def test_an_action_the_approval_gate_answered_for_never_counts_as_done(self):
        """Its answer carries no error status, and said "NOT performed" under a run reported done."""
        with patch.object(hil_approval, "decide_tool_call", AsyncMock(side_effect=self._held)):
            run = await self._run(_saves, "milk")

        (refused,) = run.results_from(FINISH_AFTER_ACTIONS_NODE)
        assert "create_tasks, called beside finish_task, has not run" in refused
        assert run.nodes().count(AGENT_NODE) == 2

    async def test_an_action_that_can_need_approval_is_read_before_the_run_reports_it(self) -> None:
        """Its report was written first: "deletion requested, nothing deleted yet", of a deleted to-do."""

        async def deletes(**_given: object) -> str:
            return "Deleted."

        last = {"task_ids": ["t-7"], "then": "finish", "ends_run_with": "Approval requested."}
        script = [
            call("retrieve_tools", {"exact_tool_names": ["delete_tasks"]}, "load"),
            call("delete_tasks", last, "s1"),
            finished("Deleted the milk to-do."),
        ]
        async with acting(deletes, "delete_tasks"), executor_graph(script) as graph:
            run = await run_graph(graph, "delete milk from my list")

        (refused,) = run.results_from(FINISH_AFTER_ACTIONS_NODE)
        assert "delete_tasks ran, but it can need the user's approval" in refused
        assert run.results_from(FINISH_NODE) == ["Deleted the milk to-do."]

    @staticmethod
    def _held(request: ToolCallRequest) -> ToolMessage | None:
        call_id = request.tool_call["id"]
        if call_id != "s0":
            return None
        return ToolMessage(
            "PENDING ap-1", tool_call_id=call_id, additional_kwargs={HIL_STATUS_KWARG: "pending"}
        )


def _recorded(result: str) -> ToolCall:
    return call("finish_task", {"result": result, "outcome": "done", "record": _RECORD}, "f")


@pytest.mark.usefixtures("gate_clears")
class TestATasksRunEndsWithItsRecord:
    """The record is all its next run knows of it, and an action that ends a run has no place for one."""

    @staticmethod
    async def _run(
        script: list[ToolCall | list[ToolCall]],
        name: str = "create_tasks",
        task_run_id: str | None = "run-1",
    ) -> GraphRun:
        async def acts(**_given: object) -> str:
            return "Done: t-7"

        async with acting(acts, name), executor_graph([*script, "unreachable"]) as graph:
            return await run_graph(graph, _WAKES_AGAIN, task_run_id=task_run_id)

    @pytest.mark.parametrize(
        ("task_run_id", "is_plain"), [("run-1", True), (None, False)], ids=["a run", "a chat"]
    )
    async def test_only_outside_one_is_an_action_asked_what_comes_after_it(
        self, task_run_id: str | None, is_plain: bool
    ) -> None:
        ran = await self._run([_recorded("Reminded.")], task_run_id=task_run_id)
        # An action that is asked is bound as its schema, which has no name of its own.
        assert ("create_tasks" in ran.bound[0]) is is_plain

    async def test_its_record_may_come_beside_its_last_action(self) -> None:
        ran = await self._run([[_save("milk", "s1"), _recorded("Added.")]])

        assert ran.results_from(FINISH_AFTER_ACTIONS_NODE) == [
            "Added.\n\nWhat the last actions returned:\n- create_tasks: Done: t-7"
        ]
        assert ran.nodes().count(AGENT_NODE) == 1

    async def test_an_action_that_ends_it_anyway_is_sent_back_for_the_record(self) -> None:
        last = _save("milk", "s1", then="finish", ends_run_with="Added.")
        ran = await self._run([last, _recorded("Added.")])

        (refused,) = ran.results_from(FINISH_AFTER_ACTIONS_NODE)
        assert "a run of a task ends with finish_task and its record" in refused
        assert ran.results_from(FINISH_NODE) == ["Added."]

    async def test_one_that_deletes_reads_the_answer_and_sends_its_record_again(self) -> None:
        load = call("retrieve_tools", {"exact_tool_names": ["delete_tasks"]}, "load")
        delete = call("delete_tasks", {"task_ids": ["t-7"]}, "d1")
        ran = await self._run(
            [load, [delete, _recorded("Asked to delete it.")], _recorded("Deleted it.")],
            "delete_tasks",
        )

        (refused,) = ran.results_from(FINISH_AFTER_ACTIONS_NODE)
        assert "delete_tasks ran, but it can need the user's approval" in refused
        assert ran.results_from(FINISH_NODE) == ["Deleted it."]


@pytest.mark.usefixtures("gate_clears")
class TestAReplyThatOnlyThought:
    """A model that stopped after thinking left no answer, and the user was told the work had failed."""

    @pytest.mark.regression
    @pytest.mark.parametrize("content", [[{"type": "reasoning", "summary": []}], ""])
    async def test_it_is_sent_back_for_an_answer_after_its_work(
        self, content: str | list[str | dict[str, object]]
    ) -> None:
        script = [
            _save("milk", "s1"),
            AIMessage(content=content),
            finished("Added milk."),
        ]
        async with acting(_saves), executor_graph(script) as graph:
            run = await run_graph(graph, "add milk to my list")

        assert run.nodes().count(NUDGE_NODE) == 1
        assert run.results_from(FINISH_NODE) == ["Added milk."]


class TestToolsBoundFromTurnOne:
    """initial_tool_ids is what the executor can do before it retrieves anything.

    A tool dropping out of that list is invisible until an agent stalls in
    production trying to use it.
    """

    @pytest.mark.parametrize(
        "tool",
        [
            "plan_steps",
            "update_steps",
            "activate_integration",
            "retrieve_tools",
            # spawn_subagent comes from the middleware stack, not
            # initial_tool_ids — it is the only tool here that depends on
            # _get_bound_tool_names recognising middleware tools.
            "spawn_subagent",
        ],
    )
    async def test_a_core_tool_needs_no_retrieval(self, tool: str):
        async with executor_graph([call(tool, {}, call_id="c1"), "ok"]) as graph:
            run = await run_graph(graph, "do the thing")

        assert REJECT_NODE not in run.nodes(), f"{tool} was treated as unbound"

    @pytest.mark.parametrize("tool", ["take_screenshot", "delete_tasks", "start_task_when"])
    async def test_a_tool_outside_the_general_space_is_not_bound_by_default(self, tool: str):
        """Uses a REGISTERED tool outside its space — an unregistered name would pass for the wrong reason."""
        async with executor_graph([call(tool, {}, call_id="c1"), "ok"]) as graph:
            run = await run_graph(graph, "do the thing")

        assert REJECT_NODE in run.nodes()
        assert not run.ran(tool)


class TestMixedTurns:
    """A model turn is not all-or-nothing: it can emit one bound tool and one unretrieved one.

    Every other test here uses a turn that is entirely one or the other, which
    leaves the routing that has to do BOTH completely unexercised.
    """

    async def test_a_bound_tool_still_runs_when_a_sibling_call_is_unbound(self):
        """Guards against the unbound branch short-circuiting the rest of the turn."""
        async with executor_graph(
            [
                [
                    {
                        "name": "plan_steps",
                        "args": {"steps": [{"content": "step one"}]},
                        "id": "p1",
                    },
                    {"name": "web_search_tool", "args": {"query": "cats"}, "id": "s1"},
                ],
                "Planned, and I will retrieve the search tool.",
            ]
        ) as graph:
            run = await run_graph(graph, "plan and search")

        assert run.ran("plan_steps"), "the bound tool was dropped because a sibling was unbound"
        assert [t["content"] for t in run.todos] == ["step one"]
        assert REJECT_NODE in run.nodes()
        assert not run.ran("web_search_tool")

    async def test_both_outcomes_are_reported_back_to_the_model(self):
        """The model needs both the result and the rejection reported back, not just one."""
        async with executor_graph(
            [
                [
                    {
                        "name": "plan_steps",
                        "args": {"steps": [{"content": "step one"}]},
                        "id": "p1",
                    },
                    {"name": "web_search_tool", "args": {"query": "cats"}, "id": "s1"},
                ],
                "Understood.",
            ]
        ) as graph:
            run = await run_graph(graph, "plan and search")

        assert run.result_for("plan_steps")
        assert "web_search_tool" in " ".join(run.results_from(REJECT_NODE))


class TestTodoState:
    async def test_planning_writes_the_todos_channel(self):
        """plan_steps is a state-mutating tool: its whole effect is the todos channel."""
        async with executor_graph(
            [plan("draft the email", "send it"), asked("Planned. Shall I go ahead?")]
        ) as graph:
            run = await run_graph(graph, "email my landlord")

        assert [t["content"] for t in run.todos] == ["draft the email", "send it"]
        assert run.ran("plan_steps")

    async def test_the_first_task_starts_in_progress_and_the_rest_wait(self):
        """All-pending or all-in-progress would both be wrong."""
        async with executor_graph([plan("one", "two", "three"), "Planned."]) as graph:
            run = await run_graph(graph, "do three things")

        assert [t["status"] for t in run.todos] == ["in_progress", "pending", "pending"]

    async def test_each_task_gets_its_own_id(self):
        """update_steps addresses tasks by id; duplicates would land an update on the wrong row."""
        async with executor_graph([plan("one", "two", "three"), "Planned."]) as graph:
            run = await run_graph(graph, "do three things")

        ids = [t["id"] for t in run.todos]
        assert len(set(ids)) == len(ids)
        assert all(ids)

    async def test_the_model_is_never_shown_a_raw_command_object(self):
        """A leaked Command(update=...) repr would read as a plan summary while the state change was lost."""
        async with executor_graph(
            [plan("draft the email", "send it"), asked("Planned. Shall I go ahead?")]
        ) as graph:
            run = await run_graph(graph, "email my landlord")

        result = run.result_for("plan_steps") or ""
        assert not result.startswith("Command("), (
            "the tool's Command was rendered into the tool message instead of applied"
        )

    async def test_a_status_update_sees_the_plan_that_was_made(self):
        """Adds a task by content, not id, since ids are generated per run and unknowable ahead of it."""
        async with executor_graph(
            [
                plan("first", "second"),
                call("update_steps", {"updates": [{"content": "third"}]}, call_id="u1"),
                "Done.",
            ]
        ) as graph:
            run = await run_graph(graph, "do three things")

        assert [t["content"] for t in run.todos] == ["first", "second", "third"]
        assert "no changes" not in (run.result_for("update_steps") or "")

    async def test_planning_reports_the_plan_back_to_the_model(self):
        async with executor_graph(
            [plan("draft the email", "send it"), asked("Planned. Shall I go ahead?")]
        ) as graph:
            run = await run_graph(graph, "email my landlord")

        result = run.result_for("plan_steps")
        assert result is not None
        assert "2 steps" in result
        assert "draft the email" in result

    async def test_planning_nothing_leaves_the_channel_empty(self):
        """An empty plan must not crash the tool or fabricate a task."""
        async with executor_graph([call("plan_steps", {"steps": []}, call_id="p1"), "ok"]) as graph:
            run = await run_graph(graph, "nothing to do")

        assert run.todos == []
        assert run.ran("plan_steps")


class TestPlanInTheThread:
    """The plan reaches the model as plan_steps' result, written into the thread where it was set.

    No hook re-renders it before each call: the next request extends the
    previous one, so the plan the model reads is the ToolMessage itself.
    """

    async def test_the_current_plan_is_put_in_front_of_the_model(self):
        async with executor_graph(
            [plan("draft the email", "send it"), asked("Planned. Shall I go ahead?")]
        ) as graph:
            run = await run_graph(graph, "email my landlord")

        [plan_result] = [
            m for m in run.last_prompt() if isinstance(m, ToolMessage) and m.name == "plan_steps"
        ]
        assert "draft the email" in str(plan_result.content)
        assert "send it" in str(plan_result.content)

    async def test_the_plan_appears_exactly_once(self):
        """Only the tool result states the plan; no system message carries a second copy."""
        async with executor_graph(
            [plan("one task", "two task"), asked("Planned. Shall I go ahead?")]
        ) as graph:
            run = await run_graph(graph, "do two things")

        holding = [m for m in run.last_prompt() if "two task" in str(m.content)]
        assert len(holding) == 1
        assert isinstance(holding[0], ToolMessage)

    async def test_the_next_call_extends_the_previous_request(self):
        """Every provider's prompt cache reuses only a shared prefix, so nothing may be rewritten ahead of the new tail."""
        async with executor_graph(
            [plan("one", "two"), asked("Planned. Shall I go ahead?")]
        ) as graph:
            run = await run_graph(graph, "do two things")

        # Compare each call to the last, however many the run made.
        assert len(run.prompts) >= 2
        for earlier, later in zip(run.prompts, run.prompts[1:], strict=False):
            assert later[: len(earlier)] == earlier


class TestTermination:
    async def test_finish_task_ends_the_run_with_its_own_result(self):
        """finish_task's result becomes the message the parent reads, not the model's trailing prose."""
        finish = {"result": "Reminded.", "outcome": "schedule", "record": _RECORD}
        async with executor_graph(
            [call("finish_task", finish, call_id="f1"), "unreachable"]
        ) as graph:
            run = await run_graph(graph, _WAKES_AGAIN)

        assert run.results_from(FINISH_NODE) == ["Reminded."]
        assert "unreachable" not in run.final_text()

    async def test_ask_user_ends_the_run_with_its_question_and_nothing_after_it_runs(self):
        """Asking is the run's other ending: the question is its result, and the run waits on it."""
        async with executor_graph(
            [asked("Which night works, Tuesday or Wednesday?"), "unreachable"]
        ) as graph:
            run = await run_graph(graph, "book me a table")

        assert run.nodes() == [AGENT_NODE, TOOLS_NODE]
        assert run.result_for(ASK_USER_TOOL_NAME) == "Which night works, Tuesday or Wednesday?"
        assert "unreachable" not in run.final_text()

    async def test_an_answer_beside_a_finish_is_read_before_the_run_ends(self):
        """Regression: the calls were dropped unrun while the run reported done; no result is taken before they ran."""
        async with executor_graph(
            [
                [
                    call("read_manual", {"topic": "tasks"}, "r1"),
                    call("finish_task", {"result": "Too soon.", "outcome": "schedule"}, "f1"),
                ],
                call(
                    "finish_task",
                    {"result": "Done.", "outcome": "schedule", "record": _RECORD},
                    "f2",
                ),
                "unreachable",
            ]
        ) as graph:
            with patch.object(hil_approval, "decide_tool_call", AsyncMock(return_value=None)):
                run = await run_graph(graph, _WAKES_AGAIN)

        assert (
            "beside calls that answer something" in run.results_from(FINISH_AFTER_ACTIONS_NODE)[0]
        )
        assert run.results_from(FINISH_NODE) == ["Done."]
        assert run.ran("read_manual")

    async def test_a_question_beside_a_finish_still_ends_the_run_waiting_on_it(self):
        """Regression: the refused finish sent the run on, which then reported done over its open question."""
        question = {"so_far": "", "question": "Which night works?", "about": "the booking"}
        async with executor_graph(
            [
                [
                    call(ASK_USER_TOOL_NAME, question, "a1"),
                    call("finish_task", {"result": "Booked.", "outcome": "done"}, "f1"),
                ],
                "unreachable",
            ]
        ) as graph:
            run = await run_graph(graph, "book me a table")

        assert run.result_for(ASK_USER_TOOL_NAME) == "Which night works?"
        assert "unreachable" not in run.final_text()
        thread = cast("list[AnyMessage]", [event.message for event in run.events])
        assert review_outcome(thread).asked == "Which night works?"

    @pytest.mark.parametrize("finishes", [True, False], ids=["and a finish", "alone"])
    async def test_a_question_asked_before_other_work_still_ends_the_run_waiting_on_it(
        self, finishes: bool
    ):
        """Regression: with a call after it in its turn the question was missed, and a refused finish read as done."""
        question = {"so_far": "", "question": "Which night works?", "about": "the booking"}
        turn = [call(ASK_USER_TOOL_NAME, question, "a1"), plan("late")]
        if finishes:
            turn.append(call("finish_task", {"result": "Booked.", "outcome": "done"}, "f1"))
        async with executor_graph([turn, "unreachable"]) as graph:
            run = await run_graph(graph, "book me a table")

        assert "unreachable" not in run.final_text()
        review = review_outcome(cast("list[AnyMessage]", [event.message for event in run.events]))
        assert (review.asked, review.declared) == ("Which night works?", None)

    async def test_a_plain_answer_with_no_work_is_sent_back_until_it_works_or_asks(self):
        # Zero tool calls on a delegated task is the "one lookup then assert a
        # conclusion" shape the finish gate exists to catch.
        async with executor_graph(["Here is your answer.", asked("Which account?")]) as graph:
            run = await run_graph(graph, "a question")

        assert run.nodes() == [AGENT_NODE, NUDGE_NODE, AGENT_NODE, TOOLS_NODE]
        assert run.result_for(ASK_USER_TOOL_NAME) == "Which account?"

    @pytest.mark.parametrize("outcome", ["ask", "blocked"])
    async def test_ask_and_blocked_no_longer_end_a_run(self, outcome: str):
        """A run finishes, or waits on a question: these two were ways to stop with neither."""
        stuck = call("finish_task", {"result": "Cannot tell.", "outcome": outcome}, "f1")
        async with executor_graph([stuck, asked("Which account?")]) as graph:
            run = await run_graph(graph, "a question")

        (refused,) = run.results_from(FINISH_NODE)
        assert "finish_task declared no valid outcome" in refused
        assert run.result_for(ASK_USER_TOOL_NAME) == "Which account?"

    async def test_finish_task_without_a_result_terminates_with_no_answer(self):
        """A missing result ends the run with no answer, which is never reported as done."""
        async with executor_graph(
            [call("finish_task", {"outcome": "schedule", "record": _RECORD}, call_id="f1")]
        ) as graph:
            run = await run_graph(graph, _WAKES_AGAIN)

        assert run.results_from(FINISH_NODE) == [""]


class TestRecursionWrapup:
    async def test_the_model_is_warned_before_it_runs_out_of_steps(self):
        """The warning is the model's one chance to wrap up before the recursion limit kills the run."""
        async with executor_graph(
            [call("plan_steps", {"steps": []}, call_id=f"c{i}") for i in range(30)]
        ) as graph:
            run = await run_graph(graph, "a long job", recursion_limit=10)

        shown = " ".join(str(m.content) for m in run.last_prompt())

        assert "almost out of steps" in shown, f"the model was never warned: {shown[-200:]!r}"
        assert "Summarize what you" in shown, "warned without being told what to do about it"

    async def test_a_short_run_is_not_warned(self):
        """Control: warning on every turn would waste tokens on work with plenty of budget left."""
        async with executor_graph([asked("Which account?")]) as graph:
            run = await run_graph(graph, "a quick job", recursion_limit=50)

        shown = " ".join(str(m.content) for m in run.last_prompt())

        assert "almost out of steps" not in shown.lower()

    async def test_a_model_slow_to_wrap_up_still_ends_with_its_report(self):
        """The live desk run: warned only ~3 turns from the limit, it died with no report delivered."""
        model = _SlowToWrapUp(responses=[AIMessage(content="unused")])
        async with executor_graph([], model=model) as graph:
            run = await run_graph(graph, "a long job", recursion_limit=EXECUTOR_SEGMENT_STEPS)
            snapshot = await graph.aget_state({"configurable": {"thread_id": "t-1"}})

        assert run.error is None, f"the run hit its step limit: {run.error}"
        assert run.final_text() == WRAPUP_REPORT
        assert all(_wrapup_notices(prompt) <= 1 for prompt in run.prompts), (
            "the notice piled up instead of riding once at the tail of each prompt"
        )
        assert not any(_is_wrapup_notice(m) for m in snapshot.values["messages"]), (
            "the notice was persisted, so the thread's next delegation would inherit it"
        )

    async def test_a_model_that_ignores_the_notice_still_stops_at_the_limit(self):
        """The notice is advice, not a stop: a run that never answers still ends in GraphRecursionError."""
        async with executor_graph(
            [call("read_manual", {"topic": _TOPICS[i % 2]}, call_id=f"c{i}") for i in range(40)]
        ) as graph:
            run = await run_graph(graph, "a long job", recursion_limit=20)

        assert isinstance(run.error, GraphRecursionError)
        assert any(_wrapup_notices(prompt) for prompt in run.prompts)

    async def test_the_model_node_writes_only_real_channels(self, caplog):
        """remaining_steps is a managed value: echoing it back was dropped with a warning every step."""
        caplog.set_level(logging.WARNING, logger="langgraph")
        async with executor_graph(
            [call("read_manual", {"topic": "tasks"}, call_id="c1"), "Read it."]
        ) as graph:
            await run_graph(graph, "read the goals manual")

        unknown = [r.getMessage() for r in caplog.records if "unknown channel" in r.getMessage()]
        assert unknown == []


#: Two topics alternated so consecutive calls differ and the repeat guard stays out of it.
_TOPICS = ("tasks", "memory")
WRAPUP_REPORT = "Report: checked everything, nothing left to do."
_WRAPUP_MARKER = "almost out of steps"
#: Tool turns a slow model still takes after it is first warned, before it answers.
_TURNS_TO_WRAP_UP = 3


def _is_wrapup_notice(message: BaseMessage) -> bool:
    return isinstance(message, HumanMessage) and _WRAPUP_MARKER in str(message.content)


def _wrapup_notices(prompt: list[BaseMessage]) -> int:
    return sum(1 for message in prompt if _is_wrapup_notice(message))


class _SlowToWrapUp(StreamingScriptedModel):
    """Works until warned, then takes _TURNS_TO_WRAP_UP more tool turns before its report.

    Streams like a real provider, so the executor runner reads its report as it would in production.
    """

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        self._prompts.append(list(messages))
        warned_turns = sum(1 for prompt in self._prompts if _wrapup_notices(prompt))
        turn = len(self._prompts)
        if warned_turns > _TURNS_TO_WRAP_UP:
            message = AIMessage(content=WRAPUP_REPORT)
        else:
            topic = _TOPICS[turn % len(_TOPICS)]
            message = AIMessage(
                content="",
                tool_calls=[call("read_manual", {"topic": topic}, call_id=f"w{turn}")],
            )
        return ChatResult(generations=[ChatGeneration(message=message)])


async def _run_through_the_runner(model: StreamingScriptedModel) -> _ExecutorResult:
    """Run the real executor runner and stream driver over the real graph; only its preparation is doubled."""
    configurable = {"thread_id": "desk-run", "user_id": "u-1"}
    run = ExecutorRun(
        stream_id="desk-stream",
        conversation_id="desk-run",
        user=AuthenticatedUser(user_id="u-1", email="u@test.local"),
        kind=RunKind.LIVE,
        task_id="desk-task",
        user_message_id=None,
    )
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    async with executor_graph([], model=model) as graph:
        ctx = SubagentExecutionContext(
            subagent_graph=graph,
            agent_name="executor_agent",
            config=cast(
                Any,
                {
                    "configurable": configurable,
                    "metadata": {"user_id": "u-1"},
                    "recursion_limit": EXECUTOR_SEGMENT_STEPS,
                },
            ),
            configurable=cast(Any, configurable),
            integration_id=EXECUTOR_INTEGRATION_ID,
            initial_state=cast(Any, {"messages": [HumanMessage("run the desk")], "todos": []}),
            stream_id=run.stream_id,
        )
        with (
            patch.object(redis_cache, "redis", redis),
            patch.object(
                executor_runner, "prepare_executor_execution", AsyncMock(return_value=(ctx, None))
            ),
        ):
            return await executor_runner._execute_executor(
                "run the desk", cast(Any, configurable), run
            )


STALL_REPORT = "Report: I kept re-reading the goals manual and learned nothing new."


class _KeepsStoppingUntilToolless(StreamingScriptedModel):
    """Claims it is done in plain text on every call it has tools for; with none bound, it reports."""

    _tools_bound: bool = PrivateAttr(default=False)

    def bind_tools(self, tools: Any, **kwargs: Any) -> _KeepsStoppingUntilToolless:
        self._tools_bound = bool(tools)
        return self

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        self._prompts.append(list(messages))
        bound, self._tools_bound = self._tools_bound, False
        text = "All done, nothing else needed." if bound else STALL_REPORT
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])


class _LoopsUntilToolless(StreamingScriptedModel):
    """Re-reads one manual on every call it has tools for; with none bound, it reports."""

    _tools_bound: bool = PrivateAttr(default=False)

    def bind_tools(self, tools: Any, **kwargs: Any) -> _LoopsUntilToolless:
        self._tools_bound = bool(tools)
        return self

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        self._prompts.append(list(messages))
        bound, self._tools_bound = self._tools_bound, False
        turn = len(self._prompts)
        message = (
            AIMessage(content="", tool_calls=[call("read_manual", {"topic": "tasks"}, f"l{turn}")])
            if bound
            else AIMessage(content=STALL_REPORT)
        )
        return ChatResult(generations=[ChatGeneration(message=message)])


class TestALoopingRunThroughTheRunner:
    """What a tracked todo's delivery receives: the runner's result, not the graph's."""

    async def test_a_looping_run_ends_stalled_with_its_report_as_the_result(self):
        model = _LoopsUntilToolless(responses=[AIMessage(content="unused")])

        result = await _run_through_the_runner(model)

        assert result.type == "final"
        assert result.text.startswith("<run_stalled>")
        assert "reason: no_progress" in result.text
        assert STALL_REPORT in result.text

    async def test_a_run_the_gate_keeps_refusing_is_wound_down_not_counted_down(self):
        """The finish gate has no count; three refused plain stops in a row are a stuck segment."""
        model = _KeepsStoppingUntilToolless(responses=[AIMessage(content="unused")])

        result = await _run_through_the_runner(model)

        assert result.text.startswith("<run_stalled>")
        assert STALL_REPORT in result.text
        # Two stuck segments of three refused stops each, then the tool-less report.
        assert len(model.prompts) <= 2 * LOOP_GUARD_CYCLE_REPEATS + 2


# The gate fails closed on a run with no identity; every real executor run carries one.
_RUN_IDENTITY: dict[str, Any] = {
    "stream_id": "repeat-stream",
    "conversation_id": "repeat-conversation",
}


class TestARepeatedCallIsNotRerun:
    """The live desk run re-issued one identical edit 28 times; each ran, so the run spun to its limit."""

    async def test_the_call_past_the_repeat_limit_never_reaches_the_tool(self):
        repeats = LOOP_GUARD_STOP_REPEAT + 2
        script: list[Any] = [
            call("read_manual", {"topic": "tasks"}, call_id=f"r{i}") for i in range(repeats)
        ]
        with patch.object(manual_tool, "get_manual", wraps=manual_tool.get_manual) as reads:
            async with executor_graph([*script, "Read it."]) as graph:
                # Refusal is background-only by contract; real runs carry that mode.
                run = await run_graph(
                    graph,
                    "read the goals manual",
                    recursion_limit=50,
                    execution_mode="background",
                    **_RUN_IDENTITY,
                )

        assert reads.call_count == LOOP_GUARD_STOP_REPEAT - 1
        refused = run.results_from(TOOLS_NODE)[LOOP_GUARD_STOP_REPEAT - 1 :]
        assert len(refused) == repeats - (LOOP_GUARD_STOP_REPEAT - 1)
        # read_manual is a declared read, so each repeat is answered from its saved result.
        assert all(text.endswith(LOOP_GUARD_REUSED_NOTE) for text in refused), refused
        assert run.final_text() == "Read it."

    async def test_the_same_call_once_per_delegation_is_never_refused(self):
        """The executor thread spans delegations: a streak counted per thread would refuse a fresh request."""
        delegations = LOOP_GUARD_STOP_REPEAT + 1
        script: list[Any] = []
        for i in range(delegations):
            script += [call("read_manual", {"topic": "tasks"}, call_id=f"d{i}"), "Read it."]
        with patch.object(manual_tool, "get_manual", wraps=manual_tool.get_manual) as reads:
            async with executor_graph(script) as graph:
                for i in range(delegations):
                    await run_graph(
                        graph,
                        f"read the goals manual ({i})",
                        thread_id="one-thread",
                        # Each delegation is its own root request, as build_agent_config mints it.
                        root_request_id=f"request-{i}",
                        **_RUN_IDENTITY,
                    )

        assert reads.call_count == delegations


class TestTheFinishGateIsPerDelegation:
    """The executor keeps ONE thread per conversation (executor_{thread_id}).

    A gate that measures the whole thread instead of the current delegation
    passes every delegation after the first on the first one's work.
    """

    async def test_it_holds_again_on_the_next_delegation_of_the_same_thread(self):
        """Two zero-tool delegations on one thread. Both must be sent back."""
        # Every entry distinct: a cycled reply reuses its message id and replaces the first one.
        script = [
            "An answer.",
            asked("Which one did you mean?", "a1"),
            "Another.",
            asked("And this one?", "a2"),
        ]
        async with executor_graph(script) as graph:
            first = await run_graph(graph, "first task", thread_id="one-thread")
            second = await run_graph(graph, "second task", thread_id="one-thread")

        assert first.nodes() == [AGENT_NODE, NUDGE_NODE, AGENT_NODE, TOOLS_NODE]
        assert second.nodes() == [AGENT_NODE, NUDGE_NODE, AGENT_NODE, TOOLS_NODE], (
            "the gate passed the second delegation on the first one's history"
        )

    async def test_a_delegation_cannot_inherit_the_previous_one_s_tool_calls(self):
        """The work check is about THIS task; the earlier task's ToolMessages must not satisfy it."""
        async with executor_graph(
            [
                call("retrieve_tools", {"exact_tool_names": ["web_search_tool"]}, call_id="r1"),
                call("web_search_tool", {"query": "cats"}, call_id="c1"),
                "Did the work.",
                "Flat answer.",
                asked("Which source should I trust?"),
            ]
        ) as graph:
            first = await run_graph(graph, "do the research", thread_id="carry-over")
            second = await run_graph(graph, "quick follow-up", thread_id="carry-over")

        assert NUDGE_NODE not in first.nodes(), "two tool calls clear the gate on their own"
        assert NUDGE_NODE in second.nodes(), (
            "the second delegation cleared the gate on the first one's tool calls"
        )


class TestARepeatingTasksRunIsNotSentBack:
    """Seen live: an hourly task's run sent its reminder, declared schedule, was sent back, and sent it again."""

    SCRIPT = (
        plan("remind the user to call mom"),
        call(
            "finish_task",
            {"result": "Reminded.", "outcome": "schedule", "record": _RECORD},
            call_id="f1",
        ),
        call(
            "finish_task",
            {"result": "Reminded again.", "outcome": "schedule", "record": _RECORD},
            call_id="f2",
        ),
    )

    async def test_its_schedule_outcome_ends_the_run_on_the_first_finish(self):
        brief = f"Execute the scheduled task: call mom\n\n{task_run_prompts.TASK_WAKES_AGAIN_BRIEF}"
        async with executor_graph(self.SCRIPT) as graph:
            run = await run_graph(graph, brief)

        assert run.results_from(FINISH_NODE) == ["Reminded."], (
            "the run was sent back to redo work its schedule already covers"
        )

    async def test_a_schedule_with_nothing_to_wake_gaia_is_still_sent_back(self):
        finish = call("finish_task", {"result": "Reminded.", "outcome": "schedule"}, call_id="f1")
        async with executor_graph([plan("remind the user to call mom"), finish]) as graph:
            run = await run_graph(graph, "check on me later about calling mom", recursion_limit=6)

        refused = run.results_from(FINISH_NODE)[0]
        assert "schedule was declared but no task of yours was left to wake you" in refused


class TestARunOfATaskLeavesARecord:
    async def test_one_that_forgets_it_is_sent_back_and_the_next_finish_is_taken(self):
        """The next run starts from an empty thread: what this one does not record, it never learns."""
        forgot = {"result": "Reminded.", "outcome": "schedule"}
        async with executor_graph(
            [
                call("finish_task", forgot, call_id="f1"),
                call("finish_task", {**forgot, "record": _RECORD}, call_id="f2"),
                "unreachable",
            ]
        ) as graph:
            run = await run_graph(graph, _WAKES_AGAIN)

        refused, taken = run.results_from(FINISH_NODE)
        assert "a run of a task ends with finish_task and its record" in refused
        assert taken == "Reminded."
        assert run.nodes() == [AGENT_NODE, FINISH_NODE, AGENT_NODE, FINISH_NODE]


class TestThreadContinuity:
    async def test_a_second_run_on_the_same_thread_sees_the_first(self):
        """The executor thread is derived from the conversation so consecutive delegations share context."""
        async with executor_graph(
            [
                asked("First answer.", "a1"),
                asked("Second answer.", "a2"),
            ]
        ) as graph:
            await run_graph(graph, "remember: the code is 1234", thread_id="shared")
            second = await run_graph(graph, "what was the code?", thread_id="shared")

        state = await graph.aget_state({"configurable": {"thread_id": "shared", "user_id": "u-1"}})
        human = [m for m in state.values["messages"] if isinstance(m, HumanMessage)]
        assert [str(m.content) for m in human] == [
            "remember: the code is 1234",
            "what was the code?",
        ]
        assert second.result_for(ASK_USER_TOOL_NAME) == "Second answer."

    async def test_separate_threads_do_not_share_history(self):
        """Two conversations must not leak into each other."""
        async with executor_graph(
            [asked("First answer.", "a1"), asked("Second answer.", "a2")]
        ) as graph:
            await run_graph(graph, "conversation one", thread_id="thread-a")
            await run_graph(graph, "conversation two", thread_id="thread-b")

        state_b = await graph.aget_state(
            {"configurable": {"thread_id": "thread-b", "user_id": "u-1"}}
        )
        human = [str(m.content) for m in state_b.values["messages"] if isinstance(m, HumanMessage)]
        assert human == ["conversation two"]


class TestARunPastItsTimeSlot:
    """Prod: runs past 25 minutes were killed, then redone or reported as stopped by the user."""

    async def _slot(self, graph: Any, run: ExecutorRun, *, slot_seconds: float) -> _ExecutorResult:
        configurable = {"thread_id": "slot-run", "user_id": "u-1", **_RUN_IDENTITY}
        ctx = SubagentExecutionContext(
            subagent_graph=graph,
            agent_name="executor_agent",
            config=cast(
                Any,
                {
                    "configurable": configurable,
                    "metadata": {"user_id": "u-1"},
                    "recursion_limit": EXECUTOR_SEGMENT_STEPS,
                },
            ),
            configurable=cast(Any, configurable),
            integration_id=EXECUTOR_INTEGRATION_ID,
            initial_state=cast(Any, {"messages": [HumanMessage("read both manuals")], "todos": []}),
            stream_id=run.stream_id,
        )
        with (
            patch.object(
                executor_runner, "prepare_executor_execution", AsyncMock(return_value=(ctx, None))
            ),
            patch.object(executor_runner, "EXECUTOR_TIME_SLOT_SECONDS", slot_seconds),
        ):
            return await executor_runner._execute_executor(
                "read both manuals", cast(Any, configurable), run
            )

    async def test_it_pauses_between_steps_and_its_continuation_redoes_none_of_them(self):
        script: list[Any] = [
            call("read_manual", {"topic": "tasks"}, call_id="r0"),
            call("read_manual", {"topic": "integrations"}, call_id="r1"),
            finished("read both manuals"),
        ]
        model = streaming_model(script)
        run = ExecutorRun(
            stream_id="slot-stream",
            conversation_id="slot-run",
            user=AuthenticatedUser(user_id="u-1", email="u@test.local"),
            kind=RunKind.LIVE,
            task_id="slot-task",
            user_message_id=None,
        )
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        with (
            patch.object(redis_cache, "redis", redis),
            patch.object(manual_tool, "get_manual", wraps=manual_tool.get_manual) as reads,
        ):
            async with executor_graph([], model=model) as graph:
                paused = await self._slot(graph, run, slot_seconds=0)
                reads_when_paused = reads.call_count
                continued = await self._slot(graph, replace(run, resumes=True), slot_seconds=3600)

        assert paused.paused is True
        assert reads_when_paused < 2, "the slot never paused the run"
        assert continued.paused is False
        assert continued.text == "read both manuals"
        assert [c.args[0] for c in reads.call_args_list] == ["tasks", "integrations"]
