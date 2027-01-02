"""E2E: a question the work of one Telegram chat asks is answered in a newer chat, and the first chat's work resumes.

Real: the chat's send step, the comms and executor graphs on the Postgres checkpointer, the
executor's ask_user wait on Postgres, answer_open_item with its reason check against the real
conversation log, the question's resume path, the conversation log. Substituted: both graphs'
model (scripted), the tool store, the memory engine and the WebSocket fan-out.

Not exercised: a real LLM (so not whether the chat agent chooses answer_open_item), the Telegram
transport, and the ask batch that announces a question of a detached chat to the bot chat (the
test addresses it the way that batch does).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage
import pytest

from app.agents.prompts.wait_prompts import QUESTION_ANSWERED_LEAD
from app.constants.chat import ConversationSource
from app.constants.waits import WaitCondition
from app.db.repositories.waits import wait_repository
from app.models.conversation_log_models import Reply, WorkStarted
from app.models.conversation_send_models import SendMessageRequest
from app.models.user_models import AuthenticatedUser
from app.services.bot_service import BotService
from app.services.conversation.send import submit_message
from app.services.delivery.chat_channel import bot_chat_address
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack, Stack, entries_of, replayed

pytestmark = pytest.mark.e2e

PLATFORM_USER = "tg-cross-chat-1"
NOTE_TAKER = "put a note-taker on my standup notes"
ASKED = "Which should I put on the standup notes: the AI one or the spreadsheet one?"
ANSWER = "the AI one"
STANDUP_DONE = "Done: the AI note-taker is on the standup notes."


async def _say(owner: AuthenticatedUser, conversation_id: str, text: str) -> None:
    body = SendMessageRequest(message_id=str(uuid4()), text=text)
    await submit_message(conversation_id, owner, body, ConversationSource.TELEGRAM)
    await drain_background_runs()


def _aim(stack: Stack, call_id: str, item_name: str) -> None:
    """Point the scripted answer_open_item call at the question the chat agent was shown."""
    (scripted,) = [
        tool_call
        for response in stack.comms_model.responses
        if isinstance(response, AIMessage)
        for tool_call in response.tool_calls
        if tool_call["id"] == call_id
    ]
    scripted["args"]["item_name"] = item_name


def _answering(call_id: str) -> Any:
    return call(
        "answer_open_item",
        {"item_number": None, "item_name": "", "user_words": ANSWER, "sure": "yes"},
        call_id=call_id,
    )


@pytest.mark.usefixtures("pg_engine")
class TestAnAnswerInANewerChat:
    async def test_the_answer_resumes_the_work_of_the_chat_that_asked_not_a_new_task(
        self, open_stack: OpenStack, owner: AuthenticatedUser
    ) -> None:
        """Seen after /new: the answer ran as a new task in the new chat and the asking chat's work stayed paused."""
        asking = await BotService.get_or_create_session(
            platform=ConversationSource.TELEGRAM.value,
            platform_user_id=PLATFORM_USER,
            channel_id=None,
            user=owner,
            is_dm=True,
        )
        executor = [
            call("ask_user", {"so_far": "", "question": ASKED, "about": "AI"}, call_id="tc_ask"),
            call("retrieve_tools", {"exact_tool_names": ["create_todo"]}, call_id="tc_find"),
            STANDUP_DONE,
        ]
        comms = [
            call("call_executor", {"task": NOTE_TAKER}, call_id="tc_1"),
            "On it.",
            ASKED,
            _answering("tc_answer"),
            "Passing that to the standup work.",
            STANDUP_DONE,
        ]

        async with open_stack(executor=executor, comms=comms) as stack:
            await _say(owner, asking, NOTE_TAKER)
            [question] = await wait_repository.find_open(
                owner.user_id, WaitCondition.QUESTION_ANSWERED
            )
            newer = await BotService.reset_session(
                platform=ConversationSource.TELEGRAM.value,
                platform_user_id=PLATFORM_USER,
                channel_id=None,
                user=owner,
                is_dm=True,
            )
            # The ask batch addresses a question of a chat nobody follows to the bot chat.
            await wait_repository.address(
                question.id,
                reply_to=bot_chat_address(ConversationSource.TELEGRAM, owner.user_id),
            )
            _aim(stack, "tc_answer", question.subject_name)
            await _say(owner, newer, ANSWER)

        assert newer != asking
        resumed = [
            messages
            for messages in stack.executor_model.chat_messages_log
            if any(QUESTION_ANSWERED_LEAD in str(m.content) for m in messages)
        ]
        assert resumed, "the work that asked was never told the answer given in the newer chat"
        said_in_asking = [
            e.text for e in await replayed(asking, owner.user_id) if isinstance(e, Reply)
        ]
        assert said_in_asking[-1] == STANDUP_DONE
        assert entries_of(await replayed(newer, owner.user_id), WorkStarted) == []
        assert await wait_repository.find_open(owner.user_id, WaitCondition.QUESTION_ANSWERED) == []
