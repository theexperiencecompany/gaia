"""E2E: a call nobody asked for runs unasked only when what its tool does stays with the user and can be undone.

Real: the worker's run step, both graphs on the Postgres checkpointer, the execute proxy, the
approval gate, its judge's code and the ledger. Substituted: both graphs' model (scripted to make
one call), the app tools (recording), and JEV, which here says of every call that nobody asked for
it, nothing objects, and its effect stays with the user.

Not exercised: a real LLM, Composio, Gmail, Google Calendar.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversation_log import ConversationLogRepository
from app.models.chat_models import ConversationModel, ConversationSource
from app.models.conversation_log_models import UserMessage
from app.models.user_models import AuthenticatedUser
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation_service import create_conversation_service
from tests.e2e._harness.gated_apps import judged, offered, run_a_todo_that_calls
from tests.e2e._harness.step_stack import OpenStack

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("pg_engine", "offline_todo_seams")]

SEND, DRAFT, LABEL = "GMAIL_SEND_EMAIL", "GMAIL_CREATE_EMAIL_DRAFT", "GMAIL_ADD_LABEL_TO_EMAIL"
EVENT, CHANGE = "GOOGLECALENDAR_CUSTOM_CREATE_EVENT", "GOOGLECALENDAR_CUSTOM_PATCH_EVENT"
COMMENT, DELETE_DOC = "LINKEDIN_CUSTOM_ADD_COMMENT", "GOOGLEDOCS_CUSTOM_DELETE_DOC"
MAIL = {"recipient_email": "ravi@finserv.example", "subject": "Hello", "body": "Hi Ravi"}
DENTIST = {"summary": "Dentist", "start_datetime": "2027-01-08T10:00:00"}

#: Runs a to-do that makes one call, and returns the tools that were called.
Does = Callable[[str, dict[str, object]], Awaitable[list[str]]]


@pytest.fixture
async def does(
    real_tool_registry: Any, open_stack: OpenStack, owner: AuthenticatedUser
) -> AsyncIterator[Does]:
    chat = str(uuid4())
    await create_conversation_service(
        ConversationModel(conversation_id=chat, source=ConversationSource.WEB), owner
    )
    log = ConversationLogStore(ConversationLogRepository(), lambda: datetime.now(UTC))
    typed = UserMessage(
        id=str(uuid4()), text="keep my week in order", surface=ConversationSource.WEB
    )
    await log.append(chat, owner.user_id, typed)
    async with offered(SEND, DRAFT, LABEL, EVENT, CHANGE, COMMENT, DELETE_DOC) as calls:
        with judged("unclear", contained=1.0):

            async def _does(tool: str, data: dict[str, object]) -> list[str]:
                await run_a_todo_that_calls(
                    tool,
                    data,
                    title="Keep my week in order",
                    made_in=chat,
                    open_stack=open_stack,
                    owner=owner,
                )
                return [name for name, _ in calls]

            yield _does


@pytest.mark.parametrize(
    ("tool", "data"),
    [
        (SEND, MAIL),
        (EVENT, {"events": [{**DENTIST, "attendees": ["ravi@finserv.example"]}]}),
        (EVENT, {"events": [{**DENTIST, "calendar_id": "team@group.calendar.example"}]}),
        # It may have guests the call does not name, and even a silent change reaches their calendars.
        (CHANGE, {"event_id": "e1", "location": "Room 2", "send_updates": "none"}),
        (COMMENT, {"post_urn": "urn:li:share:1", "text": "Nice"}),
        (DELETE_DOC, {"document_id": "d1"}),
    ],
)
async def test_a_call_that_reaches_somebody_asks_first(
    tool: str, data: dict[str, object], does: Does, owner: AuthenticatedUser
) -> None:
    assert await does(tool, data) == []
    (asked,) = await approval_ledger_repository.list_pending_for_user(owner.user_id)
    assert asked.tool_name == tool


@pytest.mark.parametrize(
    ("tool", "data"),
    [
        (EVENT, {"events": [DENTIST]}),
        (DRAFT, MAIL),
        (LABEL, {"message_id": "m1", "add_label_ids": ["Label_1"]}),
    ],
)
async def test_a_call_that_stays_with_the_user_and_can_be_undone_still_runs_unasked(
    tool: str, data: dict[str, object], does: Does, owner: AuthenticatedUser
) -> None:
    assert await does(tool, data) == [tool]
    assert await approval_ledger_repository.list_pending_for_user(owner.user_id) == []
