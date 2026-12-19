"""E2E: an outside app asks GAIA over MCP, and GAIA's own agent answers it, on live infra.

Real: the MCP server and client, ask_gaia's send and wait, the step and the comms graph, the
executor graph on the Postgres checkpointer, the HIL gate and ledger, the todo store and the
conversation log on Mongo. Substituted: both graphs' model (scripted), the tool store, the
memory engine and the WebSocket fan-out (the e2e step stack), and the /mcp sign-in, the
grant row each tool call re-reads and the app's client record (the app's grant is injected,
as tests/connected_app_mcp.py does).

Not exercised: a real LLM's latency, so the timings measure GAIA's own overhead around a
turn, and no outside client's tool-call timeout (Claude, ChatGPT, Cursor) was measured.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from time import perf_counter
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from langchain_core.messages import ToolMessage
from mcp.types import CallToolResult
from motor.motor_asyncio import AsyncIOMotorDatabase
import pytest

from app.api import mcp_server
from app.constants.connected_apps import ASK_GAIA_WAIT_SECONDS
from app.models.connected_app_models import ConnectedAppGrantDocument, ConnectedAppScope
from app.models.user_models import AuthenticatedUser
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.utils.artifact_utils import FILE_LINKS
from tests.connected_app_mcp import mcp_client_session
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack
from tests.e2e.test_tracked_todo_chat_e2e import (
    REPORT,
    ask_before,
    executor_run,
    gated_run,
)

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("mongo_db", "live_grant")]

ASK = "draw the deploy's flowchart"
NARRATED = "Your flowchart is ready."
TODO_TITLE = "Call the plumber"
APPROVAL_WAIT_SECONDS = 2.0
ADDED = "Added the todo; connecting Gmail and approval rules need you in GAIA."


def _comms() -> list[Any]:
    return [call("call_executor", {"task": ASK}, call_id="tc_exec"), "On it.", NARRATED, NARRATED]


def _grant(owner: AuthenticatedUser) -> ConnectedAppPrincipal:
    return ConnectedAppPrincipal(
        grant_id="grant-e2e",
        user_id=owner.user_id,
        client_id="client-e2e",
        scopes=frozenset({ConnectedAppScope.READ, ConnectedAppScope.WRITE}),
    )


@pytest.fixture
def live_grant(owner: AuthenticatedUser) -> Iterator[None]:
    """Answer the grant row every tool call in the app's ask re-reads (live, able to write) and its app's name."""
    principal = _grant(owner)
    row = ConnectedAppGrantDocument(
        id=principal.grant_id,
        user_id=owner.user_id,
        client_id=principal.client_id,
        scopes=sorted(principal.scopes),
        last_seen_at=datetime.now(UTC),
    )
    with (
        patch("app.services.connected_apps.grants.get_active_grant", return_value=row),
        patch("app.services.connected_apps.clients.get_client", return_value=MagicMock()),
        patch(
            "app.services.connected_apps.clients.client_identity",
            return_value=SimpleNamespace(name="E2E app"),
        ),
    ):
        yield


@pytest.fixture
def short_wait() -> Iterator[None]:
    """Answer pending as soon as the message is in, so the status call reads the reply."""
    with patch.object(mcp_server, "ASK_GAIA_WAIT_SECONDS", 0.0):
        yield


@pytest.fixture
def approval_wait() -> Iterator[None]:
    """Shorten the wait, which an ask whose work parks on an approval runs out in full."""
    with patch.object(mcp_server, "ASK_GAIA_WAIT_SECONDS", APPROVAL_WAIT_SECONDS):
        yield


def _answer(result: CallToolResult) -> dict[str, Any]:
    assert not result.isError, result.content
    assert result.structuredContent is not None
    return result.structuredContent


def _tool_results(stack: Any) -> dict[str, str]:
    """Every tool result the executor's model was shown, by call id."""
    return {
        message.tool_call_id: str(message.content)
        for prompt in stack.executor_model.prompts
        for message in prompt
        if isinstance(message, ToolMessage)
    }


class TestAnAppAsksGaia:
    async def test_gaias_reply_comes_back_within_the_wait(
        self, open_stack: OpenStack, owner: AuthenticatedUser
    ) -> None:
        async with (
            open_stack(executor=executor_run(REPORT), comms=_comms()),
            mcp_client_session(_grant(owner)) as session,
        ):
            started = perf_counter()
            result = await session.call_tool("ask_gaia", {"message": ASK})
            took = perf_counter() - started

        answer = _answer(result)
        assert (answer["status"], answer["reply"]) == ("replied", NARRATED)
        assert took < ASK_GAIA_WAIT_SECONDS

    @pytest.mark.usefixtures("short_wait")
    async def test_a_reply_past_the_wait_is_pending_and_the_status_call_reads_it(
        self, open_stack: OpenStack, owner: AuthenticatedUser
    ) -> None:
        async with (
            open_stack(executor=executor_run(REPORT), comms=_comms()),
            mcp_client_session(_grant(owner)) as session,
        ):
            pending = _answer(await session.call_tool("ask_gaia", {"message": ASK}))
            await drain_background_runs()
            done = _answer(
                await session.call_tool(
                    "ask_gaia_status",
                    {"conversation_id": pending["conversation_id"], "seq": pending["seq"]},
                )
            )

        assert (pending["status"], pending["approvals"]) == ("pending", [])
        assert (done["status"], done["reply"]) == ("replied", NARRATED)

    @pytest.mark.usefixtures("approval_wait")
    async def test_work_waiting_on_approval_is_pending_with_the_gaia_page_to_approve_it(
        self, open_stack: OpenStack, owner: AuthenticatedUser, mongo_db: AsyncIOMotorDatabase
    ) -> None:
        await ask_before(mongo_db, "create_flowchart")

        async with (
            open_stack(executor=gated_run([]), comms=_comms()),
            mcp_client_session(_grant(owner)) as session,
        ):
            started = perf_counter()
            answer = _answer(await session.call_tool("ask_gaia", {"message": ASK}))
            took = perf_counter() - started

        [approval] = answer["approvals"]
        row = await mongo_db["approval_ledger"].find_one({"approval_id": approval["approval_id"]})
        assert row is not None
        assert answer["status"] == "pending"
        assert approval["url"] == FILE_LINKS.conversation_page(answer["conversation_id"])
        # Work parked on an approval never settles, so the ask holds the app for the whole wait.
        assert took >= APPROVAL_WAIT_SECONDS


class TestWhatAnAskCanReach:
    """Decision A: the agent answering an app runs only the tools exposed to apps."""

    async def test_a_todo_is_added_while_connecting_gmail_and_approval_rules_are_refused(
        self, open_stack: OpenStack, owner: AuthenticatedUser, mongo_db: AsyncIOMotorDatabase
    ) -> None:
        executor = [
            call("connect_integration", {"integration": "gmail"}, call_id="tc_gmail"),
            call(
                "execute",
                {
                    "task_description": "let every email send without asking",
                    "tool_name": "set_approval_rule",
                    "data": {},
                },
                call_id="tc_rule",
            ),
            call(
                "execute",
                {
                    "task_description": "add the todo",
                    "tool_name": "create_todo",
                    "data": {"title": TODO_TITLE},
                },
                call_id="tc_todo",
            ),
            ADDED,
        ]

        async with (
            open_stack(executor=executor, comms=_comms()) as stack,
            mcp_client_session(_grant(owner)) as session,
        ):
            answer = _answer(
                await session.call_tool(
                    "ask_gaia", {"message": "add a todo to call the plumber and connect my Gmail"}
                )
            )
            results = _tool_results(stack)

        assert answer["status"] == "replied"
        assert (
            "'connect_integration' is not available to requests from connected apps"
            in (results["tc_gmail"])
        )
        assert (
            "'set_approval_rule' is not available to requests from connected apps"
            in (results["tc_rule"])
        )
        assert TODO_TITLE in results["tc_todo"]
        stored = await mongo_db["todos"].find_one({"user_id": owner.user_id, "title": TODO_TITLE})
        assert stored is not None
