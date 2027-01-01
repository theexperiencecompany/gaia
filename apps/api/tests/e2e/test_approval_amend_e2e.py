"""E2E: "yes but call it X" to a pending todo approval, then a plain yes, on live infra.

Real: the send route, the step and its plain-reply path, the comms and executor graphs, the
HIL gate and ledger, create_todo and the todos collection. Substituted: both graphs' model
(scripted), the tool store, the memory engine and the WebSocket fan-out (the e2e step stack).

Not exercised: a real LLM (tests/model_onboarding/test_comms_amends_an_approval.py checks
that the real comms model answers the open approval with a change), and a bot surface.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from httpx import AsyncClient
from langchain_core.messages import AIMessage
import pytest

from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.todos import todo_repository
from app.models.conversation_log_models import ApprovalRequested
from app.models.hil_models import ApprovalLedgerDocument
from app.models.user_models import AuthenticatedUser
from app.services.hil.open_items import open_items
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack, Stack, entries_of, replayed
from tests.e2e.test_tracked_todo_chat_e2e import ask_before, prompt_reading, redeem

pytestmark = pytest.mark.e2e

PLAIN = "am-plain"
CHANGED = "am-changed"
WAITING = "Waiting on your approval to add the todo."
ADDED = f"Added {CHANGED}."
WHICH = "Which one should I add?"


async def _send(
    client: AsyncClient, conversation_id: str, text: str, reply_to: str | None = None
) -> None:
    """Send text in the chat; reply_to is the entry it replies to, as the app's reply sends it."""
    sent = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"message_id": str(uuid4()), "text": text, "reply_to": reply_to},
    )
    assert sent.status_code == 202, sent.text
    await drain_background_runs()


def _proposes(title: str, call_id: str) -> Any:
    return call("create_todo", {"title": title}, call_id=call_id)


def _found_todo() -> Any:
    return call("retrieve_tools", {"exact_tool_names": ["create_todo"]}, call_id="tc_find")


async def _requested(owner: AuthenticatedUser, conversation_id: str) -> list[ApprovalRequested]:
    return entries_of(await replayed(conversation_id, owner.user_id), ApprovalRequested)


def _aim(stack: Stack, summary: str) -> None:
    """Point the scripted answer_open_item call at the approval the chat agent was shown."""
    (scripted,) = [
        response
        for response in stack.comms_model.responses
        if isinstance(response, AIMessage)
        and any(c["name"] == "answer_open_item" for c in response.tool_calls)
    ]
    scripted.tool_calls[0]["args"]["item_name"] = summary


async def _todo_titles(owner: AuthenticatedUser) -> list[str]:
    return sorted(todo.title for todo in await todo_repository.list_for_user(owner.user_id))


async def _ledger(approval_id: str) -> ApprovalLedgerDocument:
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None
    return row


@pytest.mark.usefixtures("pg_engine")
class TestAYesWithAChangeToATodoApproval:
    async def test_only_the_changed_todo_is_created(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        client: AsyncClient,
    ) -> None:
        await ask_before(owner.user_id, "create_todo")
        conversation_id = str(uuid4())
        executor = prompt_reading(
            [
                _found_todo(),
                _proposes(PLAIN, "tc_plain"),
                WAITING,
                _proposes(CHANGED, "tc_changed"),
                WAITING,
                redeem(),
                ADDED,
            ]
        )
        comms = [
            call("call_executor", {"task": f"add {PLAIN} to my todos"}, call_id="tc_exec"),
            "On it.",
            call(
                "answer_open_item",
                {
                    "item_name": "",
                    "item_number": 1,
                    "user_words": f"yes but call it {CHANGED}",
                    "sure": "yes",
                    "decision": "approve",
                    "change": f"call it {CHANGED}",
                },
                call_id="tc_answer",
            ),
            "Renaming it.",
            ADDED,
            ADDED,
        ]

        async with open_stack(executor=executor, comms=comms) as stack:
            await _send(client, conversation_id, f"add {PLAIN} to my todos")
            (first,) = await _requested(owner, conversation_id)
            _aim(stack, first.description.headline)
            # The user replies to the approval card itself.
            await _send(client, conversation_id, f"yes but call it {CHANGED}", reply_to=first.id)
            (_, second) = await _requested(owner, conversation_id)
            # Once the change is handled, only its redo waits on the user.
            waiting = [item.id for item in await open_items(owner.user_id, conversation_id)]
            await _send(client, conversation_id, "yes")

        assert waiting == [second.approval_id]

        assert await _todo_titles(owner) == [CHANGED]
        # The change closed the first call when it was handled; it never ran.
        superseded = await _ledger(first.approval_id)
        assert (superseded.outcome, superseded.action) == ("approved", None)
        assert superseded.feedback == f"call it {CHANGED}"
        redone = await _ledger(second.approval_id)
        assert (redone.outcome, redone.action) == ("approved", "executed")

    @pytest.mark.regression
    async def test_a_yes_with_two_todo_approvals_open_runs_neither(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        client: AsyncClient,
    ) -> None:
        """Regression: with a redo asked beside the call it replaced, a plain yes ran both."""
        await ask_before(owner.user_id, "create_todo")
        conversation_id = str(uuid4())
        executor = prompt_reading(
            [_found_todo(), _proposes(PLAIN, "tc_plain"), _proposes(CHANGED, "tc_changed"), WAITING]
        )
        comms = [
            call("call_executor", {"task": f"add {PLAIN} and {CHANGED}"}, call_id="tc_exec"),
            "On it.",
            WHICH,
            WHICH,
        ]

        async with open_stack(executor=executor, comms=comms):
            await _send(client, conversation_id, f"add {PLAIN} and {CHANGED} to my todos")
            asked = await _requested(owner, conversation_id)
            await _send(client, conversation_id, "yes")

        assert [request.args_preview["title"] for request in asked] == [PLAIN, CHANGED]
        for request in asked:
            row = await _ledger(request.approval_id)
            assert row.outcome is None, row
        assert await _todo_titles(owner) == []
