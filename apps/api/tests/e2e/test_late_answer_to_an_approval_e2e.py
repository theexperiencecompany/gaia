"""E2E: two approvals wait in a Telegram chat, other talk passes, then a yes and a no name one each.

Real: the chat's send step, the comms and executor graphs on the Postgres checkpointer, the
HIL gate and ledger, create_tasks, answer_open_item and its reason check against the real
conversation log. Substituted: both graphs' model (scripted), the tool store, the memory
engine and the WebSocket fan-out (the e2e step stack).

Not exercised: a real LLM (so not whether the chat agent picks anchor "named"), the Telegram
transport, and the task run that sends its approval to the chat.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage
import pytest

from app.constants.chat import ConversationSource
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.conversation_log_models import ApprovalRequested
from app.models.conversation_send_models import SendMessageRequest
from app.models.user_models import AuthenticatedUser
from app.services.bot_service import BotService
from app.services.conversation.send import submit_message
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.scripts import ask_before, prompt_reading, redeem
from tests.e2e._harness.step_stack import OpenStack, Stack, entries_of, replayed

pytestmark = pytest.mark.e2e

RUN = "Saturday run"
ERRANDS = "Saturday errands"
ADD_BOTH = f"add {RUN} and {ERRANDS} to my todos"
WAITING = "Waiting on your approval to add both todos."
UNRELATED = "Quick unrelated one: what is 12 times 12?"
LATE_YES = "Yes, create the Saturday run one"
LATE_NO = "No, skip the Saturday errands one"
ADDED = f"Added {RUN}."
SKIPPED = f"Skipped {ERRANDS}, as you declined it."


async def _say(owner: AuthenticatedUser, conversation_id: str, text: str) -> None:
    body = SendMessageRequest(message_id=str(uuid4()), text=text)
    await submit_message(conversation_id, owner, body, ConversationSource.TELEGRAM)
    await drain_background_runs()


def _answers(call_id: str, words: str, decision: str) -> Any:
    return call(
        "answer_open_item",
        {
            "item_id": "",
            "user_words": words,
            "anchor": "named",
            "sure": "yes",
            "decision": decision,
        },
        call_id=call_id,
    )


def _aim(stack: Stack, call_id: str, approval_id: str) -> None:
    """Point one scripted answer_open_item call at the approval the chat agent was shown."""
    (scripted,) = [
        tool_call
        for response in stack.comms_model.responses
        if isinstance(response, AIMessage)
        for tool_call in response.tool_calls
        if tool_call["id"] == call_id
    ]
    scripted["args"]["item_id"] = approval_id


@pytest.mark.usefixtures("pg_engine")
class TestALateAnswerToOneOfTwoOpenApprovals:
    async def test_a_yes_and_a_no_naming_each_decide_only_their_own(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
    ) -> None:
        """Regression: a late yes naming a todo's title was refused, since only an app name counted."""
        await ask_before(owner.user_id, "create_tasks")
        conversation_id = await BotService.get_or_create_session(
            platform=ConversationSource.TELEGRAM.value,
            platform_user_id="tg-late-approval-1",
            channel_id=None,
            user=owner,
            is_dm=True,
        )
        executor = prompt_reading(
            [
                call("retrieve_tools", {"exact_tool_names": ["create_tasks"]}, call_id="tc_find"),
                call("create_tasks", {"tasks": [{"title": RUN, "who": "user"}]}, call_id="tc_run"),
                call(
                    "create_tasks",
                    {"tasks": [{"title": ERRANDS, "who": "user"}]},
                    call_id="tc_errands",
                ),
                WAITING,
                redeem(),
                ADDED,
                SKIPPED,
            ]
        )
        comms = [
            call("call_executor", {"task": ADD_BOTH}, call_id="tc_exec"),
            "On it.",
            "144.",
            _answers("tc_yes", LATE_YES, "approve"),
            "Adding Saturday run.",
            ADDED,
            _answers("tc_no", LATE_NO, "deny"),
            "Skipping Saturday errands.",
            SKIPPED,
        ]

        async with open_stack(executor=executor, comms=comms) as stack:
            await _say(owner, conversation_id, ADD_BOTH)
            run, errands = entries_of(
                await replayed(conversation_id, owner.user_id), ApprovalRequested
            )
            _aim(stack, "tc_yes", run.approval_id)
            _aim(stack, "tc_no", errands.approval_id)
            await _say(owner, conversation_id, UNRELATED)
            await _say(owner, conversation_id, LATE_YES)
            after_yes = await approval_ledger_repository.get_by_approval_id(errands.approval_id)
            await _say(owner, conversation_id, LATE_NO)

        refused = {
            str(message.content)
            for messages in stack.comms_model.chat_messages_log
            for message in messages
            if isinstance(message, ToolMessage) and "isn't recorded" in str(message.content)
        }
        assert not refused
        answered = await approval_ledger_repository.get_by_approval_id(run.approval_id)
        assert answered is not None and answered.outcome == "approved"
        assert after_yes is not None and after_yes.outcome is None
        declined = await approval_ledger_repository.get_by_approval_id(errands.approval_id)
        assert declined is not None and declined.outcome == "denied"
