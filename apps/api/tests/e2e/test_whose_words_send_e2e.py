"""E2E: work GAIA does later is offered Gmail's send tool, and it sends unasked only on what the user typed.

GAIA words to-dos and workflows after what it reads, and that wording used to stand for the user's
when auto mode asks whether they authorized a call.

Real: the worker's run of a to-do and of a workflow, both graphs on the Postgres checkpointer, the execute proxy, the
approval gate, its judge's code and the ledger. Substituted: both graphs' model (scripted to send),
Gmail's send tool (recording), and JEV, which here says the user asked for whatever it is shown:
so what holds a send back is whether anything they typed names whom it goes to.

Not exercised: a real LLM, Composio, Gmail.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from arq.connections import ArqRedis
import pytest

from app.constants.waits import QUESTION_ANSWERED_TRIGGER
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.models.chat_models import ConversationModel, ConversationSource
from app.models.conversation_log_models import UserMessage
from app.models.hil_models import ApprovalLedgerDocument
from app.models.todo_models import TodoUpdate
from app.models.trigger_subscription_models import TriggerOrigin
from app.models.typed_answer import TypedAnswer
from app.models.user_models import AuthenticatedUser
from app.models.wait_models import QuestionAnsweredPayload
from app.models.workflow_models import TriggerType, UpdateWorkflowRequest, WorkflowDocument
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation_service import (
    create_conversation_service,
    get_or_create_todo_conversation,
)
from app.services.hil import ledger_decide
from app.services.tracked_todo_service import TrackedTodoService
from app.services.workflow.service import ByGaia, WorkflowService
from app.utils.timezone import Timezone
from app.workers.tasks import workflow_tasks
from app.workers.tasks.tracked_todo_tasks import _execute_on_executor, resume_tracked_todo
from app.workers.tasks.workflow_tasks import execute_workflow_by_id
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.gated_apps import Calls, judged, offered
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack
from tests.e2e.test_tracked_todo_chat_e2e import gated_run, redeem

SEND = "GMAIL_SEND_EMAIL"
OFFICE = "office@harbour.example"
TITLE = f"Email {OFFICE} to ask for the spare key"

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("pg_engine", "offline_todo_seams")]


@pytest.fixture(autouse=True)
async def mails(real_tool_registry: Any) -> AsyncIterator[Calls]:
    """Offer Gmail's send tool, and a judge that agrees to everything but knows a mail reaches people."""
    async with offered(SEND, asks_first={SEND}) as calls:
        with judged("authorized", contained=0.0):
            yield calls


def _to(mails: Calls) -> list[str]:
    return [given["recipient_email"] for _, given in mails]


def _writes_to_the_office() -> Any:
    """Script the agent to write to the office at once."""
    email = {"recipient_email": OFFICE, "subject": "Spare key", "body": "Could I have the key?"}
    return call(
        "execute",
        {"task_description": "email the office", "tool_name": SEND, "data": email},
        call_id="tc_send",
    )


async def _chat(
    owner: AuthenticatedUser, typed: str | None, source: ConversationSource = ConversationSource.WEB
) -> str:
    """Open a chat in which the user typed something; None types nothing."""
    chat = str(uuid4())
    await create_conversation_service(ConversationModel(conversation_id=chat, source=source), owner)
    if typed is not None:
        log = ConversationLogStore(ConversationLogRepository(), lambda: datetime.now(UTC))
        await log.append(
            chat, owner.user_id, UserMessage(id=str(uuid4()), text=typed, surface=source)
        )
    return chat


async def _asked_to_send(owner: AuthenticatedUser) -> ApprovalLedgerDocument:
    """Return the one ask that waits for the user, once the run has made it."""
    async with asyncio.timeout(60):
        while True:
            pending = await approval_ledger_repository.list_pending_for_user(owner.user_id)
            if pending:
                (asked,) = pending
                assert asked.tool_name == SEND
                return asked
            await asyncio.sleep(0.1)


class TestATodo:
    """GAIA words every to-do it makes, here as TITLE; only what the user typed lets one send."""

    async def _run_one_made_in(
        self, chat: str, open_stack: OpenStack, owner: AuthenticatedUser
    ) -> None:
        created = await TrackedTodoService.create_tracked_todo(
            owner.user_id,
            TITLE,
            source_conversation_id=chat,
            schedule=TodoUpdate(
                recurrence="daily", scheduled_at=datetime.now(UTC) + timedelta(days=1)
            ),
        )
        todo = await todo_repository.get_by_id(created.todo.id)
        assert todo is not None
        executor = [_writes_to_the_office(), "Wrote to the office."]
        async with open_stack(executor=executor, comms=["Done."] * 2):
            await _execute_on_executor(todo, user_tz=Timezone.utc(), user_data=owner)
            await drain_background_runs()

    @pytest.mark.parametrize(
        ("typed", "source"),
        [
            (None, ConversationSource.BACKGROUND),
            ("read my mail and keep an eye on the key", ConversationSource.WEB),
        ],
    )
    async def test_one_worded_by_gaia_asks_before_it_sends(
        self,
        mails: Calls,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        typed: str | None,
        source: ConversationSource,
    ) -> None:
        await self._run_one_made_in(await _chat(owner, typed, source), open_stack, owner)
        assert _to(mails) == []
        await _asked_to_send(owner)

    async def test_one_the_user_typed_the_request_for_sends(
        self, mails: Calls, open_stack: OpenStack, owner: AuthenticatedUser
    ) -> None:
        chat = await _chat(owner, f"write to {OFFICE} about the spare key tomorrow")
        await self._run_one_made_in(chat, open_stack, owner)
        assert _to(mails) == [OFFICE]


class TestAnAnswerTheUserTyped:
    """It is theirs for the whole run that asked, over an approval and all, and for no other run."""

    async def test_it_lasts_through_an_approval_and_ends_with_its_run(
        self, mails: Calls, open_stack: OpenStack, owner: AuthenticatedUser, worker_pool: ArqRedis
    ) -> None:
        await user_repository.set_hil_preference_fields(
            owner.user_id, tool_overrides={"create_flowchart": True}
        )
        created = await TrackedTodoService.create_tracked_todo(
            owner.user_id,
            "The spare key",
            schedule=TodoUpdate(
                recurrence="daily", scheduled_at=datetime.now(UTC) + timedelta(days=1)
            ),
        )
        todo = await todo_repository.get_by_id(created.todo.id)
        assert todo is not None
        chat = await get_or_create_todo_conversation(owner.user_id, todo.id, todo.title)
        answered = TriggerOrigin(
            subscription_id="q1",
            trigger_name=QUESTION_ANSWERED_TRIGGER,
            payload=QuestionAnsweredPayload(
                conversation_id=chat,
                question="Whom do I ask for the key?",
                answer=f"Email {OFFICE}",
                typed=f"Email {OFFICE}",
            ).model_dump(),
        )
        executor = gated_run(
            [
                # Resumed by the approval: it draws, and then writes to whom the user named.
                redeem(),
                _writes_to_the_office(),
                "Wrote to the office.",
                # The next day's run, which nobody answered anything.
                _writes_to_the_office(),
                "It waits for a yes.",
            ]
        )
        async with open_stack(executor=executor, comms=["Done."] * 4):
            await _execute_on_executor(
                todo, user_tz=Timezone.utc(), user_data=owner, origin=answered
            )
            await drain_background_runs()
            assert _to(mails) == []
            (asked,) = await approval_ledger_repository.list_pending_for_user(owner.user_id)
            await ledger_decide.decide_ledger(
                asked.approval_id, user_id=owner.user_id, kind="approve", via="chat"
            )
            await drain_background_runs()
            await resume_tracked_todo({}, todo.id, chat, asked.approval_id, asked.summary)
            await drain_background_runs()
            assert _to(mails) == [OFFICE]
            assert asked.answered == TypedAnswer(
                question="Whom do I ask for the key?", words=f"Email {OFFICE}"
            )
            settled = await approval_ledger_repository.get_by_approval_id(asked.approval_id)
            assert settled is not None and settled.answered is None

            await _execute_on_executor(todo, user_tz=Timezone.utc(), user_data=owner)
            await drain_background_runs()
        assert _to(mails) == [OFFICE]
        await _asked_to_send(owner)


class TestAWorkflow:
    """The same, for a workflow GAIA made or reworded, beside one the user wrote in the editor."""

    async def _fire(
        self, workflow: WorkflowDocument, open_stack: OpenStack, owner: AuthenticatedUser
    ) -> None:
        """Fire it with an agent that writes to the office; an ask it waits on is declined."""
        executor = [
            _writes_to_the_office(),
            call(
                "decline_playbook",
                {"kind": "unstable_discovery", "reason": "one mail"},
                call_id="tc_decline",
            ),
            "Wrote to the office.",
        ]
        hand_off = call("call_executor", {"task": "Run it", "for_messages": []}, call_id="tc_exec")
        with (
            patch.object(workflow_tasks, "is_paid", AsyncMock(return_value=True)),
            patch.object(workflow_tasks, "notify_workflow_result", AsyncMock()),
            patch("app.services.hil.resume.WorkflowQueueService.queue_workflow_execution"),
        ):
            async with open_stack(executor=executor, comms=[hand_off, "On it.", "Done.", "Done."]):
                fire = asyncio.create_task(
                    execute_workflow_by_id({}, workflow.id, {"trigger_type": TriggerType.MANUAL})
                )
                if not self.sends:
                    asked = await _asked_to_send(owner)
                    await ledger_decide.decide_ledger(
                        asked.approval_id, user_id=owner.user_id, kind="deny", via="chat"
                    )
                await asyncio.wait_for(fire, timeout=60)
                await drain_background_runs()

    sends = False

    @pytest.mark.parametrize(
        ("typed", "source"),
        [
            (None, ConversationSource.BACKGROUND),
            ("read my mail and keep an eye on the key", ConversationSource.WEB),
        ],
    )
    async def test_one_worded_by_gaia_asks_before_it_sends(
        self,
        mails: Calls,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        workflow: WorkflowDocument,
        typed: str | None,
        source: ConversationSource,
    ) -> None:
        edit = UpdateWorkflowRequest(title=TITLE, description=TITLE)
        chat = ByGaia(await _chat(owner, typed, source))
        await WorkflowService.update_workflow(workflow.id, edit, owner.user_id, by_gaia=chat)
        await self._fire(workflow, open_stack, owner)
        assert _to(mails) == []

    async def test_one_the_user_rewrote_in_the_editor_sends_whoever_worded_it_before(
        self,
        mails: Calls,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        workflow: WorkflowDocument,
    ) -> None:
        self.sends = True
        gaias = ByGaia(await _chat(owner, None, ConversationSource.BACKGROUND))
        for edit, by in (
            (UpdateWorkflowRequest(title="Keys", description="Look for the key"), gaias),
            (UpdateWorkflowRequest(title=TITLE, description=TITLE), None),
        ):
            await WorkflowService.update_workflow(workflow.id, edit, owner.user_id, by_gaia=by)
        await self._fire(workflow, open_stack, owner)
        assert _to(mails) == [OFFICE]
