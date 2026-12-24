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

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.chat_models import ConversationModel, ConversationSource
from app.models.todo_models import TodoUpdate
from app.models.user_models import AuthenticatedUser
from app.services.conversation_service import (
    create_conversation_service,
    get_or_create_todo_conversation,
)
from app.services.tracked_todo_service import TrackedTodoService
from tests.e2e._harness.gated_apps import judged, offered, run_a_todo_that_calls
from tests.e2e._harness.step_stack import OpenStack

SEND = "GMAIL_SEND_EMAIL"
OFFICE = "office@harbour.example"
TITLE = f"Email {OFFICE} to ask for the spare key"

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("pg_engine", "offline_todo_seams")]

#: Makes the to-do from a chat, runs it with an agent that writes to the office at once, and returns
#: its id and whom it wrote to.
RunMadeIn = Callable[[str], Awaitable[tuple[str, list[str]]]]


@pytest.fixture
async def run_made_in(
    real_tool_registry: Any, open_stack: OpenStack, owner: AuthenticatedUser
) -> AsyncIterator[RunMadeIn]:
    email = {"recipient_email": OFFICE, "subject": "Spare key", "body": "Could I have the key?"}
    async with offered(SEND, asks_first={SEND}) as calls:
        with judged("authorized", contained=1.0):

            async def _run(chat: str) -> tuple[str, list[str]]:
                todo_id = await run_a_todo_that_calls(
                    SEND, email, title=TITLE, made_in=chat, open_stack=open_stack, owner=owner
                )
                return todo_id, [given["recipient_email"] for _, given in calls]

            yield _run


async def test_a_todo_gaia_made_while_reading_mail_asks_before_it_sends(
    run_made_in: RunMadeIn, owner: AuthenticatedUser
) -> None:
    desk = await TrackedTodoService.create_tracked_todo(
        owner.user_id,
        "Inbox desk",
        schedule=TodoUpdate(recurrence="daily", scheduled_at=datetime.now(UTC) + timedelta(days=1)),
    )
    desks_chat = await get_or_create_todo_conversation(owner.user_id, desk.todo.id, "Inbox desk")

    todo_id, sent = await run_made_in(desks_chat)

    assert sent == []
    (asked,) = await approval_ledger_repository.list_pending_for_user(owner.user_id)
    assert (asked.tool_name, asked.owner_id) == (SEND, todo_id)


async def test_a_todo_the_user_asked_for_in_a_chat_is_their_word_and_sends(
    run_made_in: RunMadeIn, owner: AuthenticatedUser
) -> None:
    chat = str(uuid4())
    await create_conversation_service(
        ConversationModel(conversation_id=chat, source=ConversationSource.WEB), owner
    )

    _todo_id, sent = await run_made_in(chat)

    assert sent == [OFFICE]
