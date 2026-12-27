"""When the finish_task written beside a run's last actions may stand, and what those actions add to it."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, AnyMessage, InvalidToolCall, ToolCall, ToolMessage
import pytest

from app.agents.core import finish_beside
from app.agents.core.finish_beside import beside_problem, returned_beside
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.general import FINISH_TASK_NAME
from app.constants.hil import HIL_STATUS_KWARG
from app.constants.llm import (
    FINISH_ACTION_RESULT_MAX_CHARS,
    FINISH_BESIDE_FAILED,
    FINISH_BESIDE_GATED,
    FINISH_BESIDE_HELD_BACK,
    FINISH_BESIDE_OTHER_CALLS,
)
from app.constants.mcp import (
    MCP_INTEGRATION_ID_METADATA_KEY,
    MCP_SERVER_NAME_METADATA_KEY,
)
from app.models.execute_models import ToolEffect
from app.services.hil.tool_key import MCPToolIdentity
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from tests.factories import make_tool

pytestmark = pytest.mark.unit

_USER = "6812f0b3c9a14e2b7d5a91cc"
_FINISH = ToolCall(name=FINISH_TASK_NAME, args={"result": "Done."}, id="f", type="tool_call")


def _step(*names: str) -> AIMessage:
    calls = [ToolCall(name=n, args={"x": i}, id=f"c{i}") for i, n in enumerate(names)]
    return AIMessage("", tool_calls=[*calls, _FINISH])


def _answers(*texts: str) -> list[AnyMessage]:
    return [ToolMessage(text, tool_call_id=f"c{i}") for i, text in enumerate(texts)]


_ON_A_SERVER = {
    MCP_INTEGRATION_ID_METADATA_KEY: "posthog",
    MCP_SERVER_NAME_METADATA_KEY: "archive_item",
    MCP_ANNOTATIONS_METADATA_KEY: {"destructiveHint": True},
}


def _resolved(name: str, effect: ToolEffect) -> ResolvedTool:
    tool = make_tool(name, name, _ON_A_SERVER if name.startswith("posthog_") else None)
    return ResolvedTool(name, tool, is_integration=False, declared_effect=effect)


@pytest.fixture(autouse=True)
def gated() -> Iterator[AsyncMock]:
    """Resolve get_* as a read and anything else as a write; delete_* can need approval."""

    async def find(user_id: str | None, name: str) -> ResolvedTool | None:
        assert user_id == _USER
        if name == "gone":
            return None
        return _resolved(name, ToolEffect.READ if name.startswith("get_") else ToolEffect.WRITE)

    async def destructive(name: str, *_: object, **__: object) -> bool:
        return name.startswith("delete_")

    with (
        patch.object(finish_beside, "find_tool", find),
        patch.object(finish_beside, "is_tool_destructive", AsyncMock(side_effect=destructive)) as g,
    ):
        yield g


@pytest.mark.parametrize(
    ("names", "texts", "problem"),
    [
        (["create_todo"], ["Saved."], None),
        (["create_todo", "edit"], ["Saved.", "Edited."], None),
        (["gone"], ["Saved."], None),
        (["create_todo", "edit"], ["Saved."], FINISH_BESIDE_FAILED.format(tool="edit")),
        (["create_todo"], ["Error: full"], FINISH_BESIDE_FAILED.format(tool="create_todo")),
        (["create_todo", "get_weather"], ["Saved.", "Rain."], FINISH_BESIDE_OTHER_CALLS),
        (["bash"], ["ok"], FINISH_BESIDE_OTHER_CALLS),
        (["delete_todo"], ["Deleted."], FINISH_BESIDE_GATED.format(tool="delete_todo")),
    ],
    ids=["one", "two", "unknown", "unanswered", "failed", "a-read", "for-its-output", "approval"],
)
async def test_an_ending_stands_only_on_actions_whose_answer_it_could_know(
    names: list[str], texts: list[str], problem: str | None
) -> None:
    assert await beside_problem(_step(*names), _answers(*texts), _USER) == problem


async def test_a_tool_that_asks_every_time_is_read_first_whatever_it_is_called() -> None:
    with patch.object(finish_beside, "asks_every_time", return_value=True) as asks:
        problem = await beside_problem(_step("create_todo"), _answers("Saved."), _USER)

    assert problem == FINISH_BESIDE_GATED.format(tool="create_todo")
    asks.assert_called_once_with("create_todo", {"x": 0})


@pytest.mark.parametrize(("name", "description"), [("create_todo", "create_todo"), ("gone", "")])
async def test_the_approval_check_reads_the_tool_that_ran(
    gated: AsyncMock, name: str, description: str
) -> None:
    await beside_problem(_step(name), _answers("Saved."), _USER)
    gated.assert_awaited_once_with(name, description, destructive_hint=None, mcp_tool=None)


async def test_the_approval_check_hears_what_an_apps_own_server_says_of_its_tool(
    gated: AsyncMock,
) -> None:
    name = "posthog_archive_item"
    await beside_problem(_step(name), _answers("Archived."), _USER)
    gated.assert_awaited_once_with(
        name,
        name,
        destructive_hint=True,
        mcp_tool=MCPToolIdentity(integration_id="posthog", server_name="archive_item"),
    )


async def test_an_action_the_gate_answered_for_has_not_run() -> None:
    held = ToolMessage("PENDING", tool_call_id="c0", additional_kwargs={HIL_STATUS_KWARG: "p"})
    problem = await beside_problem(_step("create_todo"), [held], _USER)
    assert problem == FINISH_BESIDE_HELD_BACK.format(tool="create_todo")


async def test_a_call_too_broken_to_run_is_a_failure_beside_the_ending() -> None:
    step = _step("create_todo")
    step.invalid_tool_calls = [
        InvalidToolCall(name="edit", args="{", id="b", error=None, type="invalid_tool_call"),
        InvalidToolCall(name="write", args="{", id="b2", error=None, type="invalid_tool_call"),
    ]
    problem = await beside_problem(step, _answers("Saved."), _USER)
    assert problem == FINISH_BESIDE_FAILED.format(tool="edit")


def test_the_result_carries_what_each_action_returned_and_nothing_of_the_step_list() -> None:
    step = _step("create_todo", "update_tasks", "edit", "write")
    assert returned_beside(step, _answers("Saved t-7.", "2 of 2", "Edited.")) == (
        "\n\nWhat the last actions returned:\n- create_todo: Saved t-7.\n- edit: Edited."
    )


def test_actions_with_nothing_to_add_leave_the_result_as_it_was() -> None:
    assert returned_beside(_step("update_tasks"), _answers("1 of 1")) == ""


async def test_bounded_clean_read_can_finish_beside_but_oversized_or_offloaded_bounces() -> None:
    assert await beside_problem(_step("get_today_todos"), _answers('["milk"]'), _USER) is None
    assert (
        await beside_problem(
            _step("get_today_todos"),
            _answers("a" * (FINISH_ACTION_RESULT_MAX_CHARS + 10)),
            _USER,
        )
        == FINISH_BESIDE_OTHER_CALLS
    )
    assert (
        await beside_problem(
            _step("get_today_todos"),
            _answers("Saved to /workspace/tool-outputs/out.json"),
            _USER,
        )
        == FINISH_BESIDE_OTHER_CALLS
    )


def test_a_long_answer_is_cut_to_its_ids_and_links() -> None:
    added = returned_beside(_step("create_todo"), _answers("a" * 5_000))
    line = added.removeprefix("\n\nWhat the last actions returned:\n- create_todo: ")
    assert 0 < len(line) <= FINISH_ACTION_RESULT_MAX_CHARS


async def test_multi_step_run_cannot_finish_beside_and_drop_prior_work() -> None:
    setup = ToolMessage("Activated todos", tool_call_id="prev_0", name="activate_integration")
    prior_write = ToolMessage("Updated todo #1", tool_call_id="prev_1", name="update_todo")
    prior_research = ToolMessage("Scraped numbers", tool_call_id="prev_b", name="browser_python")
    many_writes = [
        ToolMessage(f"Write {i}", tool_call_id=f"p{i}", name="update_todo") for i in range(3)
    ]
    current = _answers("Added subtask.")
    # Setup or 1-2 light writes can fast-finish, and returned_beside carries prior write confirmations too.
    assert await beside_problem(_step("create_todo"), [setup, *current], _USER) is None
    assert await beside_problem(_step("create_todo"), [prior_write, *current], _USER) is None
    assert "update_todo: Updated todo #1" in returned_beside(
        _step("create_todo"), [prior_write, *current]
    )
    # Heavy research/browser/bash runs or 3+ prior work calls MUST bounce to full finish_task.
    assert (
        await beside_problem(_step("create_todo"), [prior_research, *current], _USER)
        == FINISH_BESIDE_OTHER_CALLS
    )
    assert (
        await beside_problem(_step("create_todo"), [*many_writes, *current], _USER)
        == FINISH_BESIDE_OTHER_CALLS
    )
