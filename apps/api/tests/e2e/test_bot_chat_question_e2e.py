"""E2E: the work in a followed Telegram chat asks to confirm a delete, and one "yes" there carries it out.

Real: the chat's send step, the comms and executor graphs on the Postgres checkpointer, the
executor's own search and delete reminder tools on the real reminders table, its ask_user wait
on Postgres, the conversation log. Substituted: both graphs' model (scripted), the reply
classifier (JEV), the tool store, the memory engine and the WebSocket fan-out.

Not exercised: a real LLM (so not whether the chat agent chooses call_executor for the yes),
the Telegram transport.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.agents.prompts.wait_prompts import QUESTION_ANSWERED_LEAD
from app.constants.chat import ConversationSource
from app.constants.hil import HIL_JEV_ANSWER_QUESTION_KEY
from app.constants.waits import WaitCondition
from app.db.repositories.reminders import reminder_repository
from app.db.repositories.waits import wait_repository
from app.models.conversation_log_models import Reply
from app.models.conversation_send_models import SendMessageRequest
from app.models.jev_models import JevDecisionsResponse, JevNoulAnswer
from app.models.reminder_models import (
    CreateReminderRequest,
    ReminderDocument,
    ReminderStatus,
    StaticReminderPayload,
)
from app.models.user_models import AuthenticatedUser
from app.services.bot_service import BotService
from app.services.conversation.send import submit_message
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack, replayed

pytestmark = pytest.mark.e2e

REMINDER_TITLE = "WHOOP nightly journal"
REMOVE = "nvm remove the nightly check in for journal"
CONFIRM = "Cancel only the WHOOP nightly journal reminder?"
CANCELLED = "Done: the WHOOP nightly journal reminder is cancelled."
JEV_CALL = "app.services.hil.question_reply.post_decisions"


@contextmanager
def _a_yes_reads_as_the_answer() -> Iterator[None]:
    body = JevDecisionsResponse(
        answers={HIL_JEV_ANSWER_QUESTION_KEY: JevNoulAnswer(type="noul", noul=0.95)}
    )
    with patch(JEV_CALL, AsyncMock(return_value=body)):
        yield


async def _say(owner: AuthenticatedUser, conversation_id: str, text: str) -> None:
    body = SendMessageRequest(message_id=str(uuid4()), text=text)
    await submit_message(conversation_id, owner, body, ConversationSource.TELEGRAM)
    await drain_background_runs()


async def _bot_says(conversation_id: str, user_id: str) -> list[str]:
    return [e.text for e in await replayed(conversation_id, user_id) if isinstance(e, Reply)]


def _find_reminder_tools() -> Any:
    return call(
        "retrieve_tools",
        {"exact_tool_names": ["search_reminders_tool", "delete_reminder_tool"]},
        call_id="tc_find",
    )


@pytest.mark.usefixtures("pg_engine")
class TestAConfirmedDeleteInAFollowedBotChat:
    async def test_one_yes_to_the_confirm_question_cancels_the_reminder(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
    ) -> None:
        created = await reminder_repository.create(
            ReminderDocument(
                **CreateReminderRequest(
                    payload=StaticReminderPayload(title=REMINDER_TITLE, body="How was today?"),
                    scheduled_at=datetime.now(UTC) + timedelta(hours=6),
                    timezone="UTC",
                ).model_dump(),
                user_id=owner.user_id,
            )
        )
        conversation_id = await BotService.get_or_create_session(
            platform=ConversationSource.TELEGRAM.value,
            platform_user_id="tg-confirm-1",
            channel_id=None,
            user=owner,
            is_dm=True,
        )
        executor = [
            _find_reminder_tools(),
            call("search_reminders_tool", {"query": "WHOOP"}, call_id="tc_search"),
            call(
                "ask_user",
                {
                    "question": CONFIRM,
                    "about": "the WHOOP nightly journal reminder",
                    "choices": ["Yes, cancel only that one", "No, leave it active"],
                },
                call_id="tc_ask",
            ),
            _find_reminder_tools(),
            call("delete_reminder_tool", {"reminder_id": created.id}, call_id="tc_del"),
            CANCELLED,
        ]
        comms = [
            call("call_executor", {"task": REMOVE}, call_id="tc_first"),
            "On it.",
            CONFIRM,
            call(
                "call_executor",
                {"task": "yes", "irreversible_approved": True, "for_messages": [10]},
                call_id="tc_yes",
            ),
            "On it.",
            CANCELLED,
        ]

        async with open_stack(executor=executor, comms=comms) as stack:
            with _a_yes_reads_as_the_answer():
                await _say(owner, conversation_id, REMOVE)
                await _say(owner, conversation_id, "yes")

        answering = [
            messages
            for messages in stack.executor_model.chat_messages_log
            if any(QUESTION_ANSWERED_LEAD in str(m.content) for m in messages)
        ]
        assert answering, "the executor's second run was never told it was answering the question"
        said = await _bot_says(conversation_id, owner.user_id)
        assert not any("Nothing is waiting" in line for line in said)
        assert said.count(CONFIRM) == 1
        reminder = await reminder_repository.get_for_user(created.id, owner.user_id)
        assert reminder is not None
        assert reminder.status == ReminderStatus.CANCELLED
        assert await wait_repository.find_open(owner.user_id, WaitCondition.QUESTION_ANSWERED) == []
