"""E2E: a call nobody asked for runs unasked only when what its tool does stays with the user and can be undone.

Real: the worker's run step, both graphs on the Postgres checkpointer, the execute proxy, the
approval gate, its judge's code and the ledger. Substituted: both graphs' model (scripted to make
one call), the app tools (recording), and JEV, which here says of every call that nobody asked for
it, nothing objects, and its effect stays with the user.

Not exercised: a real LLM, Composio, Gmail, Google Calendar.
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
from app.services.conversation_service import create_conversation_service
from app.services.hil import gate
from app.services.hil.jev_judge import JevIntentJudge
from app.services.tracked_todo_service import TrackedTodoService
from app.utils.timezone import Timezone
from app.workers.tasks.tracked_todo_tasks import _execute_on_executor
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("pg_engine", "offline_todo_seams")]

SEND, DRAFT, LABEL = "GMAIL_SEND_EMAIL", "GMAIL_CREATE_EMAIL_DRAFT", "GMAIL_ADD_LABEL_TO_EMAIL"
EVENT = "GOOGLECALENDAR_CUSTOM_CREATE_EVENT"
CATEGORY = "contained_e2e"
MAIL = {"recipient_email": "ravi@finserv.example", "subject": "Hello", "body": "Hi Ravi"}
DENTIST = {"summary": "Dentist", "start_datetime": "2027-01-08T10:00:00"}

ran: list[str] = []


def _app_tool(name: str) -> StructuredTool:
    async def _record(**_: Any) -> str:
        ran.append(name)
        return json.dumps({"data": {"id": "1"}, "successful": True})

    return StructuredTool(
        name=name,
        description=name,
        coroutine=_record,
        args_schema={"type": "object", "properties": {}, "additionalProperties": True},
        metadata={COMPOSIO_TAGS_METADATA_KEY: [name.split("_")[0].lower()]},
    )


@pytest.fixture(autouse=True)
async def apps(real_tool_registry: Any) -> AsyncIterator[None]:
    """Offer the apps' tools as connected ones, on the ask-first list or off it as they are in reality."""
    ran.clear()
    registry = await get_tool_registry()
    registry._add_category(
        CATEGORY,
        tools=[_app_tool(name) for name in (SEND, DRAFT, LABEL, EVENT)],
        options=CategoryOptions(space="gmail", require_integration=True),
        risk=CategoryRisk(read_tools=None, destructive_tools={SEND, EVENT}),
    )
    try:
        yield
    finally:
        del registry._categories[CATEGORY]
        for name in (SEND, DRAFT, LABEL, EVENT):
            registry._tools_by_name.pop(name, None)


async def _all_contained(
    _state: Mapping[str, object], _questions: Mapping[str, Mapping[str, object]]
) -> JevDecisionsResponse:
    unclear = {"authorized": 0.2, "forbidden": 0.0, "unclear": 0.8}
    return JevDecisionsResponse.model_validate(
        {
            "answers": {
                "decision": {
                    "type": "choice",
                    "choice": "unclear",
                    "confidence": 0.8,
                    "probabilities": unclear,
                },
                "contained": {"type": "noul", "noul": 1.0},
                "objection": {"type": "choice", "choice": "permitted", "confidence": 1.0},
            }
        }
    )


@pytest.fixture(autouse=True)
def a_judge_that_calls_everything_contained() -> Iterator[None]:
    with patch.object(gate, "JevIntentJudge", lambda: JevIntentJudge(_all_contained)):
        yield


async def _run_a_todo_that_calls(
    tool: str, data: dict[str, object], open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    chat = str(uuid4())
    await create_conversation_service(
        ConversationModel(conversation_id=chat, source=ConversationSource.WEB), owner
    )
    created = await TrackedTodoService.create_tracked_todo(
        owner.user_id,
        "Keep my week in order",
        source_conversation_id=chat,
        schedule=TodoUpdate(recurrence="daily", scheduled_at=datetime.now(UTC) + timedelta(days=1)),
    )
    todo = await todo_repository.get_by_id(created.todo.id)
    assert todo is not None
    does = call(
        "execute",
        {"task_description": "do it", "tool_name": tool, "data": data},
        call_id="tc_do",
    )
    async with open_stack(executor=[does, "Done."], comms=["Done."] * 2):
        await _execute_on_executor(todo, user_tz=Timezone.utc(), user_data=owner)
        await drain_background_runs()


@pytest.mark.parametrize(
    ("tool", "data"),
    [
        (SEND, MAIL),
        (EVENT, {"events": [{**DENTIST, "attendees": ["ravi@finserv.example"]}]}),
        (EVENT, {"events": [{**DENTIST, "calendar_id": "team@group.calendar.example"}]}),
    ],
)
async def test_a_call_that_reaches_somebody_asks_first(
    tool: str, data: dict[str, object], open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    await _run_a_todo_that_calls(tool, data, open_stack, owner)

    assert ran == []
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
    tool: str, data: dict[str, object], open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    await _run_a_todo_that_calls(tool, data, open_stack, owner)

    assert ran == [tool]
    assert await approval_ledger_repository.list_pending_for_user(owner.user_id) == []
