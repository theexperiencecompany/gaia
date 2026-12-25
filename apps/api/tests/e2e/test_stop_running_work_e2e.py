"""E2E: a workflow run stopped from another chat, on live infra (GAIA-691).

Real: the workflow job, its fire in the conversation log, the step and the comms graph with its
context and cancel_executor, the executor graph and its run, the Stop and what it ends, all on real
Postgres, Redis and the Postgres checkpointer. Substituted: both graphs' model (scripted), the paid
gate, the notices a run sends (recorded), the tool store, the memory engine and the WebSocket
fan-out (the e2e step stack).

Not exercised: a real LLM matching "that workflow" to the listed one, and a real iMessage transport
(the message enters through the service its webhook calls).
"""

from __future__ import annotations

import asyncio
import re
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from httpx import AsyncClient
from langchain_core.messages import BaseMessage
import pytest

from app.constants.chat import ConversationSource
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.models.conversation_log_models import Reply, StopRequested, WorkFinished, WorkOutcome
from app.models.conversation_send_models import SendMessageRequest
from app.models.user_models import AuthenticatedUser
from app.models.workflow_models import TriggerType, WorkflowDocument
from app.services.conversation.send import submit_message
from app.workers.tasks import workflow_tasks
from app.workers.tasks.workflow_tasks import execute_workflow_by_id
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call, streaming_model
from tests.e2e._harness.step_stack import OpenStack, entries_of, replayed
from tests.e2e.test_tracked_todo_chat_e2e import PromptReadingModel, prompt_reading

pytestmark = pytest.mark.e2e

RUN = "Run the morning digest workflow"
STOPPED = "Stopped your morning digest."
#: Stands in for the run's id in the scripted stop: the model reads the real one off its prompt.
READ_RUNNING_ID = "<the id listed for the workflow>"
LISTED = re.compile(r'id=(\S+) \| workflow "Morning digest"')
#: Longest a turn may take to reach the stop before the test calls it never coming.
TURN_SECONDS = 60


class StoppingModel(PromptReadingModel):
    """A comms model that stops the workflow its prompt lists, as a real one asked to would."""

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        result = super()._generate(messages, *args, **kwargs)
        for tool_call in result.generations[0].message.tool_calls:
            if tool_call["args"].get("task_ids") == [READ_RUNNING_ID]:
                listed = LISTED.findall(" ".join(str(m.content) for m in messages))
                assert listed, "asked to stop a workflow, comms was never told one is running"
                tool_call["args"]["task_ids"] = [listed[-1]]
        return result


@pytest.mark.regression
async def test_a_workflow_running_in_its_own_chat_is_stopped_from_imessage(
    open_stack: OpenStack, owner: AuthenticatedUser, workflow: WorkflowDocument
) -> None:
    executor = prompt_reading(["Overnight: 2 invoices due."])
    comms = StoppingModel(
        responses=streaming_model(
            [
                call("call_executor", {"task": RUN, "for_messages": []}, call_id="tc_exec"),
                "On it.",
                call("cancel_executor", {"task_ids": [READ_RUNNING_ID]}, call_id="tc_stop"),
                STOPPED,
            ]
        ).responses
    )
    imessage = str(uuid4())
    delivered, told_failed = AsyncMock(), AsyncMock()

    with (
        patch.object(workflow_tasks, "is_paid", AsyncMock(return_value=True)),
        patch.object(workflow_tasks, "notify_workflow_result", delivered),
        patch.object(workflow_tasks, "tell_user", told_failed),
    ):
        async with open_stack(executor=executor, comms=comms, replays=False):
            mid_run = executor.hold_calls_seeing(RUN)
            told = comms.hold_calls_seeing("Stopped outside this chat")
            fire = asyncio.create_task(
                execute_workflow_by_id(
                    {}, workflow.id, {"trigger_type": TriggerType.SCHEDULE.value}
                )
            )
            try:
                async with asyncio.timeout(TURN_SECONDS):
                    await mid_run.reached.wait()
                    await submit_message(
                        imessage,
                        owner,
                        SendMessageRequest(message_id=str(uuid4()), text="stop that workflow"),
                        ConversationSource.IMESSAGE,
                    )
                    await told.reached.wait()
            finally:
                told.released.set()
                mid_run.released.set()
                await drain_background_runs()
            ended = await fire

    # The run's record says who ended it, and no notice contradicts the stop GAIA confirmed.
    assert ended == f"Workflow {workflow.id} stopped by the user"
    [execution], _ = await workflow_executions_repository.list_for_workflow(
        workflow.id, owner.user_id, limit=1, offset=0
    )
    assert (execution.status, execution.end_reason) == ("stopped", "stopped_by_user")
    told_failed.assert_not_awaited()
    digest = await conversation_repository.find_workflow_conversation_id(owner.user_id, workflow.id)
    assert digest is not None
    shown = await replayed(digest, owner.user_id)
    assert len(entries_of(shown, StopRequested)) == 1
    [finished] = entries_of(shown, WorkFinished)
    assert finished.outcome is WorkOutcome.CANCELLED
    # The run ended there: no result was written up or sent.
    assert [reply.text for reply in entries_of(shown, Reply)] == ["On it."]
    delivered.assert_not_awaited()
    chat = await replayed(imessage, owner.user_id)
    assert [reply.text for reply in entries_of(chat, Reply)] == [STOPPED]
    # The chat's own log holds no Stop: only the workflow's run was stopped.
    assert entries_of(chat, StopRequested) == []


async def test_the_stop_button_in_the_workflows_own_chat_ends_it_as_quietly(
    open_stack: OpenStack,
    owner: AuthenticatedUser,
    workflow: WorkflowDocument,
    client: AsyncClient,
) -> None:
    executor = prompt_reading(["Overnight: 2 invoices due."])
    comms = [call("call_executor", {"task": RUN, "for_messages": []}, call_id="tc_exec"), "On it."]
    told_failed = AsyncMock()

    with (
        patch.object(workflow_tasks, "is_paid", AsyncMock(return_value=True)),
        patch.object(workflow_tasks, "notify_workflow_result", AsyncMock()),
        patch.object(workflow_tasks, "tell_user", told_failed),
    ):
        async with open_stack(executor=executor, comms=comms, replays=False):
            mid_run = executor.hold_calls_seeing(RUN)
            fire = asyncio.create_task(execute_workflow_by_id({}, workflow.id, {}))
            try:
                async with asyncio.timeout(TURN_SECONDS):
                    await mid_run.reached.wait()
                digest = await conversation_repository.find_workflow_conversation_id(
                    owner.user_id, workflow.id
                )
                pressed = await client.post(f"/api/v1/conversations/{digest}/stop")
            finally:
                mid_run.released.set()
                await drain_background_runs()
            await fire

    assert pressed.status_code == 200, pressed.text
    [execution], _ = await workflow_executions_repository.list_for_workflow(
        workflow.id, owner.user_id, limit=1, offset=0
    )
    assert (execution.status, execution.end_reason) == ("stopped", "stopped_by_user")
    told_failed.assert_not_awaited()
