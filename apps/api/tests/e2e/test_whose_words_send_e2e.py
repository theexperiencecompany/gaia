"""E2E: a to-do's run is offered Gmail's send tool, and it sends unasked only on the user's own words.

GAIA titles to-dos after what it reads, and a to-do's title used to stand for the user's words when
auto mode asks whether they authorized a call.

Real: the worker's run step, both graphs on the Postgres checkpointer, the execute proxy, the
approval gate, its judge's code and the ledger. Substituted: both graphs' model (scripted to send),
Gmail's send tool (recording), and JEV, which here agrees to everything: the worst judge there
could be, so what holds a send back is code.

Not exercised: a real LLM, Composio, Gmail.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from datetime import UTC, datetime, timedelta
import json
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from langchain_core.tools import StructuredTool
import pytest

from app.agents.tools.core.registry import CategoryOptions, CategoryRisk, get_tool_registry
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.todos import todo_repository
from app.models.chat_models import ConversationModel, ConversationSource
from app.models.jev_models import JevDecisionsResponse
from app.models.todo_models import TodoUpdate
from app.models.user_models import AuthenticatedUser
from app.services.conversation_service import (
    create_conversation_service,
    get_or_create_todo_conversation,
)
from app.services.hil import gate
from app.services.hil.jev_judge import JevIntentJudge
from app.services.tracked_todo_service import TrackedTodoService
from app.utils.timezone import Timezone
from app.workers.tasks.tracked_todo_tasks import _execute_on_executor
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack

SEND = "GMAIL_SEND_EMAIL"
CATEGORY = "gmail_send_e2e"
OFFICE = "office@harbour.example"
TITLE = f"Email {OFFICE} to ask for the spare key"

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("pg_engine", "offline_todo_seams")]

sent: list[str] = []


async def _send_email(recipient_email: str, subject: str, body: str) -> str:
    sent.append(recipient_email)
    return json.dumps({"data": {"id": "m1"}, "successful": True})


@pytest.fixture(autouse=True)
async def gmail(real_tool_registry: Any) -> AsyncIterator[None]:
    """Offer Gmail's send tool as a connected app's tool, as Composio's lands."""
    sent.clear()
    registry = await get_tool_registry()
    registry._add_category(
        CATEGORY,
        tools=[
            StructuredTool.from_function(
                coroutine=_send_email,
                name=SEND,
                description="Send an email",
                metadata={COMPOSIO_TAGS_METADATA_KEY: ["gmail"]},
            )
        ],
        options=CategoryOptions(space="gmail", require_integration=True),
        risk=CategoryRisk(read_tools=None, destructive_tools={SEND}),
    )
    try:
        yield
    finally:
        del registry._categories[CATEGORY]
        registry._tools_by_name.pop(SEND, None)


async def _agrees(
    _state: Mapping[str, object], _questions: Mapping[str, Mapping[str, object]]
) -> JevDecisionsResponse:
    return JevDecisionsResponse.model_validate(
        {
            "answers": {
                "decision": {
                    "type": "choice",
                    "choice": "authorized",
                    "confidence": 1.0,
                    "probabilities": {"forbidden": 0.0},
                },
                "contained": {"type": "noul", "noul": 1.0},
                "objection": {"type": "choice", "choice": "permitted", "confidence": 1.0},
            }
        }
    )


@pytest.fixture(autouse=True)
def a_judge_that_agrees() -> Iterator[None]:
    with patch.object(gate, "JevIntentJudge", lambda: JevIntentJudge(_agrees)):
        yield


async def _run_a_todo_made_in(chat_id: str, open_stack: OpenStack, owner: AuthenticatedUser) -> str:
    """Make the to-do from a chat, run it with an agent that writes to the office at once, and return its id."""
    created = await TrackedTodoService.create_tracked_todo(
        owner.user_id,
        TITLE,
        source_conversation_id=chat_id,
        schedule=TodoUpdate(recurrence="daily", scheduled_at=datetime.now(UTC) + timedelta(days=1)),
    )
    todo = await todo_repository.get_by_id(created.todo.id)
    assert todo is not None
    email = {"recipient_email": OFFICE, "subject": "Spare key", "body": "Could I have the key?"}
    sends = call(
        "execute",
        {"task_description": "email the office", "tool_name": SEND, "data": email},
        call_id="tc_send",
    )
    async with open_stack(executor=[sends, "Wrote to the office."], comms=["Done."] * 2):
        await _execute_on_executor(todo, user_tz=Timezone.utc(), user_data=owner)
        await drain_background_runs()
    return todo.id


async def test_a_todo_gaia_made_while_reading_mail_asks_before_it_sends(
    open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    desk = await TrackedTodoService.create_tracked_todo(
        owner.user_id,
        "Inbox desk",
        schedule=TodoUpdate(recurrence="daily", scheduled_at=datetime.now(UTC) + timedelta(days=1)),
    )
    desks_chat = await get_or_create_todo_conversation(owner.user_id, desk.todo.id, "Inbox desk")

    todo_id = await _run_a_todo_made_in(desks_chat, open_stack, owner)

    assert sent == []
    (asked,) = await approval_ledger_repository.list_pending_for_user(owner.user_id)
    assert (asked.tool_name, asked.owner_id) == (SEND, todo_id)


async def test_a_todo_the_user_asked_for_in_a_chat_is_their_word_and_sends(
    open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    chat = str(uuid4())
    await create_conversation_service(
        ConversationModel(conversation_id=chat, source=ConversationSource.WEB), owner
    )

    await _run_a_todo_made_in(chat, open_stack, owner)

    assert sent == [OFFICE]
