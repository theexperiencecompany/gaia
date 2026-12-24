"""E2E: a task's run is offered Gmail's send tool, and it sends unasked only on the user's own words.

GAIA titles tasks after what it reads, and a task's title used to stand for the user's words when
auto mode asks whether they authorized a call.

Real: the engine's start and the worker's run job, both graphs on the Postgres checkpointer, the
execute proxy, the approval gate, its judge's code and the ledger. Substituted: both graphs' model
(scripted to send), Gmail's send tool (recording), and JEV, which here agrees to everything: the
worst judge there could be, so what holds a send back is code.

Not exercised: a real LLM, Composio, Gmail.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from datetime import UTC, datetime
import json
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.tools import StructuredTool
import pytest

from app.agents.tools.core.registry import CategoryOptions, CategoryRisk, get_tool_registry
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY
from app.constants.tasks import TaskAssignee
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.jev_models import JevDecisionsResponse
from app.models.task_models import TaskAnswer, TaskExtras
from app.models.user_models import AuthenticatedUser
from app.schemas.tasks import TaskCreateRequest
from app.services.hil import gate
from app.services.hil.jev_judge import JevIntentJudge
from app.services.tasks import writing
from app.services.tasks.engine import checks
from app.services.tasks.engine.starting import run_now, start_due
from app.workers.tasks.task_run_tasks import execute_task_run
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack

SEND = "GMAIL_SEND_EMAIL"
CATEGORY = "gmail_send_e2e"
OFFICE = "office@harbour.example"
ASK_THE_OFFICE = f"Email {OFFICE} to ask for the spare key"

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
                "go_ahead": {"type": "choice", "choice": "authorized", "confidence": 1.0},
            }
        }
    )


@pytest.fixture(autouse=True)
def a_judge_that_agrees() -> Iterator[None]:
    with patch.object(gate, "JevIntentJudge", lambda: JevIntentJudge(_agrees)):
        yield


@pytest.fixture(autouse=True)
def paying() -> Iterator[None]:
    """Make the owner someone a run may start for; billing and activity have their own tests."""
    with (
        patch.object(checks, "is_paid", AsyncMock(return_value=True)),
        patch.object(checks, "_is_onboarded", AsyncMock(return_value=True)),
        patch.object(checks, "enforce_cost_budget", AsyncMock()),
        patch("app.services.tasks.engine.telling.is_paid", AsyncMock(return_value=True)),
    ):
        yield


pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("pg_engine", "worker_pool")]


def _sends() -> list[Any]:
    """Script a run that writes to the office at once."""
    email = {"recipient_email": OFFICE, "subject": "Spare key", "body": "Could I have the key?"}
    return [
        call(
            "execute",
            {"task_description": "email the office", "tool_name": SEND, "data": email},
            call_id="tc_send",
        ),
        "Wrote to the office.",
    ]


async def test_work_left_over_from_a_mail_asks_before_it_sends(
    open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    task = await writing.create_task(
        owner.user_id,
        TaskCreateRequest(title=ASK_THE_OFFICE, assignee=TaskAssignee.GAIA),
        "UTC",
        extras=TaskExtras(external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t1")),
    )
    left = TaskAnswer(note=ASK_THE_OFFICE, is_left_over=True)
    now = datetime.now(UTC)
    await task_event_repository.answer(owner.user_id, task.id, "left_over:m1", left, now)

    async with open_stack(executor=_sends(), comms=["It waits for your yes."]):
        await start_due(datetime.now(UTC))
        run = await task_run_repository.live(task.id)
        assert run is not None
        await execute_task_run({}, run.id)
        await drain_background_runs()

    assert sent == []
    (asked,) = await approval_ledger_repository.list_pending_for_user(owner.user_id)
    assert (asked.tool_name, asked.owner_id) == (SEND, task.id)


async def test_the_users_own_task_of_that_name_is_their_word_and_sends(
    open_stack: OpenStack, owner: AuthenticatedUser
) -> None:
    task = await writing.create_task(
        owner.user_id,
        TaskCreateRequest(title=ASK_THE_OFFICE, assignee=TaskAssignee.GAIA),
        "UTC",
    )

    async with open_stack(executor=_sends(), comms=["Sent."]):
        run = await run_now(owner.user_id, task.id, datetime.now(UTC))
        await execute_task_run({}, run.id)
        await drain_background_runs()

    assert sent == [OFFICE]
