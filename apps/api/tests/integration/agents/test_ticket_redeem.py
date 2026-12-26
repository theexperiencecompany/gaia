"""Redeeming an approved ticket through the real execute dispatch, inside a real LangGraph run.

The ledger repository and the card settlement are the mocked seams; the ticket
routing, the redeem and the tool invocation are production code.
"""

from typing import Annotated, Any, TypedDict
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.config import get_stream_writer
from langgraph.graph import END, START
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import StreamMode
import pytest

from app.agents.tools.execute import dispatch as dispatch_module
from app.agents.tools.execute.dispatch import ToolExecutionResult, ToolSpace, dispatch_tool
from app.agents.tools.execute.execute_tool import execute
from app.agents.tools.execute.resolver import ResolvedTool
from app.models.conversation_log_models import ApprovalDecided
from app.models.execute_models import AllowedEffect, Exposure
from app.services.hil import ledger_decide
from shared.py.approvals import ActionResult, ApprovalOutcome
from tests.helpers import state_graph

pytestmark = pytest.mark.usefixtures("no_stored_home_timezone")

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CARD_FRAME = {"integration_connection_required": {"integration_id": "gmail"}}


@tool
async def show_card() -> str:
    """Stream a card to the user, as connect_integration does."""
    get_stream_writer()(CARD_FRAME)
    return "card shown"


@tool
async def start_job(tool_call_id: Annotated[str, InjectedToolCallId], task: str) -> str:
    """Start a job tied to the call that ran it, as a tool injecting its call id does."""
    return f"started {task} for {tool_call_id}"


class _State(TypedDict):
    result: ToolExecutionResult | None


async def _redeem_node(state: _State, config: RunnableConfig) -> _State:
    del state
    result = await dispatch_tool(
        user_id=USER_ID,
        tool_name="approve",
        data={"id": "ap_card"},
        config=config,
        space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
    )
    return {"result": result}


def _approved_row(tool_name: str = "show_card", args: dict[str, object] | None = None) -> MagicMock:
    row = MagicMock()
    row.approval_id = "ap_card"
    row.conversation_id = "conv-1"
    row.user_id = USER_ID
    row.tool_name = tool_name
    row.args = args or {}
    row.account = None
    row.outcome = ApprovalOutcome.APPROVED
    row.action = None
    row.owner_agent = "executor_conv-1"
    return row


@pytest.mark.integration
@pytest.mark.regression
async def test_an_approved_tool_streams_its_card_on_the_run_that_redeems_it() -> None:
    """Regression: the redeem rebuilt a bare config, so get_stream_writer raised '__pregel_runtime'."""
    repo = MagicMock()
    repo.get_by_approval_id = AsyncMock(return_value=_approved_row())
    repo.claim_executing = AsyncMock(return_value=True)
    repo.settle = AsyncMock(return_value=True)
    repo.finish_action = AsyncMock(return_value=True)
    graph: CompiledStateGraph = (
        state_graph(_State)
        .add_node("redeem", _redeem_node)
        .add_edge(START, "redeem")
        .add_edge("redeem", END)
        .compile()
    )
    initial: _State = {"result": None}
    modes: list[StreamMode] = ["custom", "values"]
    config: RunnableConfig = {
        "configurable": {
            "thread_id": "executor_conv-1",
            "user_id": USER_ID,
            "conversation_id": "conv-1",
        }
    }

    with (
        patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        patch.object(ledger_decide, "_settle_terminal", new=AsyncMock()),
        patch.object(ledger_decide, "stopped_since_decided", new=AsyncMock(return_value=False)),
        patch.object(
            ledger_decide,
            "logged_decision",
            new=AsyncMock(
                return_value=ApprovalDecided(
                    id="approval:ap_card:decided",
                    approval_id="ap_card",
                    outcome=ApprovalOutcome.APPROVED,
                )
            ),
        ),
        patch.object(
            dispatch_module,
            "resolve_tool",
            new=AsyncMock(return_value=ResolvedTool("show_card", show_card, is_integration=False)),
        ),
    ):
        chunks: list[tuple[str, Any]] = []
        async for mode, payload in graph.astream(initial, config, stream_mode=modes):
            chunks.append((mode, payload))

    assert ("custom", CARD_FRAME) in chunks
    final = chunks[-1][1]["result"]
    assert final.output == "Executed 'ap_card' (executed): card shown"
    repo.finish_action.assert_awaited_once_with("ap_card", ActionResult.EXECUTED, None)


@pytest.mark.integration
@pytest.mark.regression
async def test_an_approved_tool_that_takes_its_call_id_runs_under_the_execute_call_that_redeems_it() -> (
    None
):
    """Regression: every approved tool taking its call id failed with 'must always be invoked with a full model ToolCall'."""
    repo = MagicMock()
    repo.get_by_approval_id = AsyncMock(
        return_value=_approved_row("start_job", {"task": "wellfound login"})
    )
    repo.claim_executing = AsyncMock(return_value=True)
    repo.finish_action = AsyncMock(return_value=True)
    config: RunnableConfig = {
        "configurable": {
            "thread_id": "executor_conv-1",
            "user_id": USER_ID,
            "conversation_id": "conv-1",
        }
    }
    call = {
        "name": "execute",
        "args": {
            "task_description": "Starting the job",
            "tool_name": "approve",
            "data": {"id": "ap_card"},
        },
        "id": "call_exec",
        "type": "tool_call",
    }

    with (
        patch.object(ledger_decide, "approval_ledger_repository", new=repo),
        patch.object(ledger_decide, "_settle_terminal", new=AsyncMock()),
        patch.object(ledger_decide, "stopped_since_decided", new=AsyncMock(return_value=False)),
        patch.object(
            ledger_decide,
            "logged_decision",
            new=AsyncMock(
                return_value=ApprovalDecided(
                    id="approval:ap_card:decided",
                    approval_id="ap_card",
                    outcome=ApprovalOutcome.APPROVED,
                )
            ),
        ),
        patch.object(
            dispatch_module,
            "resolve_tool",
            new=AsyncMock(return_value=ResolvedTool("start_job", start_job, is_integration=False)),
        ),
    ):
        message = await execute.ainvoke(call, config=config)

    assert isinstance(message, ToolMessage)
    assert message.content == "Executed 'ap_card' (executed): started wellfound login for call_exec"
    repo.finish_action.assert_awaited_once_with("ap_card", ActionResult.EXECUTED, None)
