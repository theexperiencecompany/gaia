"""E2E: a workflow run waits on an approval, the user approves, and the resumed run carries it out once.

Real: execute_workflow_by_id for both fires, the comms and executor graphs, the HIL gate and
ledger, decide_ledger and the resume driver that builds the resumed fire's context,
create_todo and the todos table, on real Postgres, Redis and the Postgres checkpointer.
Substituted: both graphs' model (scripted), the paid gate, the tool store, the memory engine
and the WebSocket fan-out (the e2e step stack).

Not exercised: ARQ picking the resumed fire up (the test runs the context it was queued with),
and a real LLM reading the ticket.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.todos import todo_repository
from app.models.conversation_log_models import WorkFinished
from app.models.hil_models import ApprovalLedgerDocument
from app.models.user_models import AuthenticatedUser
from app.models.workflow_models import TriggerType, WorkflowDocument
from app.services.hil import ledger_decide
from app.workers.tasks import workflow_tasks
from app.workers.tasks.workflow_tasks import execute_workflow_by_id
from tests._harness.waits import until
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack, entries_of, replayed
from tests.e2e.test_tracked_todo_chat_e2e import ask_before, prompt_reading, redeem

pytestmark = pytest.mark.e2e

TITLE = "Saturday run"
WAITING = "Waiting on your approval to add the todo."
ADDED = f"Added {TITLE}."


def _declines(call_id: str) -> Any:
    """Settle the workflow run's playbook check, which a briefed run must before it stops."""
    return call(
        "decline_playbook",
        {"kind": "unstable_discovery", "reason": "the step waits on the user"},
        call_id=call_id,
    )


async def _parked_on_its_ask(user_id: str) -> ApprovalLedgerDocument:
    """Return the approval the run asked, once the run has ended waiting on it."""

    async def asked() -> ApprovalLedgerDocument | None:
        pending = await approval_ledger_repository.list_pending_for_user(user_id)
        shown = await replayed(pending[0].conversation_id, user_id) if pending else []
        return pending[0] if entries_of(shown, WorkFinished) else None

    parked = await until(asked, "the run ending on its ask", within=60)
    assert parked is not None
    return parked


def _hand_off(call_id: str) -> Any:
    return call("call_executor", {"task": "Run the workflow", "for_messages": []}, call_id=call_id)


@pytest.mark.regression
async def test_an_approved_step_runs_once_in_the_resumed_workflow(
    open_stack: OpenStack,
    owner: AuthenticatedUser,
    workflow: WorkflowDocument,
) -> None:
    """Regression: the resumed fire dropped its approval ticket, so it proposed the step again."""
    await ask_before(owner.user_id, "create_todo")
    executor = prompt_reading(
        [
            call("retrieve_tools", {"exact_tool_names": ["create_todo"]}, call_id="tc_find"),
            call("create_todo", {"title": TITLE}, call_id="tc_todo"),
            _declines("tc_decline_1"),
            WAITING,
            redeem(),
            _declines("tc_decline_2"),
            ADDED,
        ]
    )
    comms = [_hand_off("tc_first"), "On it.", _hand_off("tc_resumed"), "On it.", ADDED]
    queued = AsyncMock(return_value=True)
    with (
        patch.object(workflow_tasks, "is_paid", AsyncMock(return_value=True)),
        patch.object(workflow_tasks, "notify_workflow_result", AsyncMock()),
        patch("app.services.hil.resume.WorkflowQueueService.queue_workflow_execution", queued),
    ):
        async with open_stack(executor=executor, comms=comms):
            # The fire waits on its run, which waits on the user, so the user decides meanwhile.
            first = asyncio.create_task(
                execute_workflow_by_id({}, workflow.id, {"trigger_type": TriggerType.MANUAL})
            )
            asked = await _parked_on_its_ask(owner.user_id)
            await ledger_decide.decide_ledger(
                asked.approval_id, user_id=owner.user_id, kind="approve", via="chat"
            )
            await asyncio.wait_for(first, timeout=60)
            await drain_background_runs()
            [(workflow_id, _, context)] = [resumed.args for resumed in queued.await_args_list]
            await execute_workflow_by_id({}, workflow_id, context)
            await drain_background_runs()

    todos = await todo_repository.list_for_user(owner.user_id)
    assert [todo.title for todo in todos] == [TITLE]
    assert await approval_ledger_repository.list_pending_for_user(owner.user_id) == []
    row = await approval_ledger_repository.get_by_approval_id(asked.approval_id)
    assert row is not None and (row.outcome, row.action) == ("approved", "executed")
