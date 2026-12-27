"""An action can end the run it is the last of: what is offered, and what the reply becomes."""

from typing import Any

from langchain_core.messages import AIMessage, InvalidToolCall, ToolCall
from langchain_core.tools import BaseTool, StructuredTool, tool
import pytest

from app.agents.core.last_action import offer_last_action, settle_last_action
from app.constants.general import ASK_USER_TOOL_NAME, FINISH_TASK_NAME
from tests.helpers import at


def _tool(name: str) -> BaseTool:
    async def body(title: str) -> str:
        """Do it."""
        return title

    return tool(name)(body)


@pytest.mark.parametrize("name", ["create_tasks", "edit", "execute", "delete_tasks"])
def test_an_action_must_say_what_comes_after_it(name: str) -> None:
    (offered,) = offer_last_action([_tool(name)])

    assert at(offered, "function", "parameters", "required") == ["title", "then"]
    asked = at(offered, "function", "parameters", "properties")
    assert asked["then"]["enum"] == ["finish", "continue"]
    assert list(asked) == ["title", "then", "ends_run_with"]


@pytest.mark.parametrize(
    "name",
    [
        "search_tasks",
        "read",
        "bash",
        "run_on_device",
        "update_steps",
        FINISH_TASK_NAME,
        ASK_USER_TOOL_NAME,
    ],
)
def test_what_is_called_for_its_answer_is_offered_as_it_is(name: str) -> None:
    plain = _tool(name)
    assert offer_last_action([plain]) == [plain]


def test_an_action_that_takes_nothing_still_says_what_comes_after_it() -> None:
    async def body() -> str:
        """Do it."""
        return ""

    (offered,) = offer_last_action([tool("create_backup")(body)])

    assert at(offered, "function", "parameters", "required") == ["then"]
    assert list(at(offered, "function", "parameters", "properties")) == ["then", "ends_run_with"]


def test_an_apps_tool_whose_server_lists_no_arguments_is_offered_too() -> None:
    bare = StructuredTool(
        name="create_backup", description="Do it.", args_schema={"type": "object"}, func=str
    )
    (offered,) = offer_last_action([bare])

    assert list(at(offered, "function", "parameters", "properties")) == ["then", "ends_run_with"]


def test_the_ending_is_a_whole_call_named_after_the_first_action_that_asked_for_it() -> None:
    last = {"title": "milk", "then": "finish", "ends_run_with": "Added."}
    reply = settle_last_action(
        AIMessage(
            "", tool_calls=[_call("edit", "a", title="x"), _call("create_tasks", "b", **last)]
        )
    )
    assert reply.tool_calls[-1] == {
        "name": FINISH_TASK_NAME,
        "args": {"result": "Added.", "outcome": "done"},
        "id": "b_end",
        "type": "tool_call",
    }


def test_a_tool_offered_as_an_action_keeps_its_own_schema() -> None:
    action = _tool("create_tasks")
    offer_last_action([action])
    assert list(action.args) == ["title"]


def _call(name: str, call_id: str = "c1", /, **args: object) -> ToolCall:
    return ToolCall(name=name, args=args, id=call_id, type="tool_call")


def _settled(*calls: ToolCall) -> list[tuple[str, dict[str, Any]]]:
    reply = settle_last_action(AIMessage("", tool_calls=list(calls)))
    return [(call["name"], call["args"]) for call in reply.tool_calls]


def test_finish_becomes_an_ending_beside_the_action_and_neither_argument_reaches_the_tool() -> None:
    assert _settled(
        _call("create_tasks", title="milk", then="finish", ends_run_with=" Added. ")
    ) == [
        ("create_tasks", {"title": "milk"}),
        (FINISH_TASK_NAME, {"result": "Added.", "outcome": "done"}),
    ]


@pytest.mark.parametrize(
    "said",
    [
        {"then": "continue", "ends_run_with": "Added."},
        {"then": "finish"},
        {"then": "finish", "ends_run_with": "  "},
        {"then": "finish", "ends_run_with": None},
        {},
    ],
)
def test_without_both_a_finish_and_a_report_the_run_goes_on(said: dict[str, object]) -> None:
    assert _settled(_call("create_tasks", title="milk", **said)) == [
        ("create_tasks", {"title": "milk"})
    ]


def test_a_call_too_broken_to_run_beside_the_last_action_keeps_the_run_going() -> None:
    """The run ended as done, and nobody learned that the second to-do was never added."""
    last = _call("create_tasks", title="milk", then="finish", ends_run_with="Both added.")
    broken = InvalidToolCall(
        name="create_tasks", args='{"title": "eg', id="c2", error=None, type="invalid_tool_call"
    )

    reply = settle_last_action(AIMessage("", tool_calls=[last], invalid_tool_calls=[broken]))

    assert [(call["name"], call["args"]) for call in reply.tool_calls] == [
        ("create_tasks", {"title": "milk"})
    ]


def test_the_last_of_several_actions_ends_the_run_for_all_of_them() -> None:
    settled = _settled(
        _call("create_tasks", "a", title="milk", then="continue"),
        _call("create_tasks", "b", title="eggs", then="finish", ends_run_with="Both added."),
    )
    assert settled[-1] == (FINISH_TASK_NAME, {"result": "Both added.", "outcome": "done"})


def test_several_last_actions_share_one_ending() -> None:
    done = {"then": "finish", "ends_run_with": "Both added."}
    more = {"then": "finish", "ends_run_with": "Milk added."}
    settled = _settled(
        _call("create_tasks", "a", title="milk", **more),
        _call("create_tasks", "b", title="eggs", **done),
        _call("create_tasks", "c", title="tea", **done),
    )
    assert settled[-1] == (
        FINISH_TASK_NAME,
        {"result": "Milk added.\nBoth added.", "outcome": "done"},
    )
    assert len(settled) == 4


@pytest.mark.parametrize("ending", [FINISH_TASK_NAME, ASK_USER_TOOL_NAME])
def test_an_ending_the_reply_already_makes_is_the_only_one(ending: str) -> None:
    settled = _settled(
        _call("create_tasks", title="milk", then="finish", ends_run_with="Added."), _call(ending)
    )
    assert [name for name, _ in settled] == ["create_tasks", ending]


@pytest.mark.parametrize(
    ("name", "args", "outcome"),
    [
        ("create_tasks", {"tasks": [{"who": "gaia", "check_again": "3d"}]}, "schedule"),
        ("start_task_when", {"start": {"kind": "watch", "watch": "a new phone"}}, "schedule"),
        ("create_tasks", {"tasks": [{"who": "user", "starts": [{"kind": "schedule"}]}]}, "done"),
    ],
)
def test_the_outcome_is_what_the_actions_leave_behind(
    name: str, args: dict[str, object], outcome: str
) -> None:
    settled = _settled(_call(name, **args, then="finish", ends_run_with="Set."))
    assert settled[-1][1]["outcome"] == outcome
