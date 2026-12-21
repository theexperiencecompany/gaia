"""E2E: what a chat message's work made in an app reaches the chat agent from the work's own calls.

Founder: asked for a draft, GAIA said "it's in your drafts", then searched Gmail for the draft it
had just written. The work's report was the model's prose and left the draft out, so the chat
agent had nothing to show and sent work to fetch it again.

Real: the send route, the step and the comms graph, the executor graph on the Postgres
checkpointer, the execute proxy, finalize's reading of the run's thread, the read-only
classification from the tool's own metadata, the conversation log on Postgres and the chat
agent's input built from it. Substituted: both graphs' model (scripted, recording its prompts),
and Gmail: a registry tool standing in for Composio's, returning Gmail's create-draft shape.

Not exercised: a real LLM (so not whether a real chat agent shows the draft rather than fetch
it), Composio, Gmail, and the draft's card (the Gmail hooks' own suite covers it).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
from typing import Any
from uuid import uuid4

from httpx import AsyncClient
from langchain_core.tools import StructuredTool
import pytest

from app.agents.tools.core.registry import CategoryOptions, CategoryRisk, get_tool_registry
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY, MCP_READ_ONLY_HINT
from app.models.conversation_log_models import WorkFinished
from app.models.user_models import AuthenticatedUser
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack, entries_of, replayed

pytestmark = pytest.mark.e2e

DRAFT_TOOL = "GMAIL_CREATE_EMAIL_DRAFT"
READ_TOOL = "GMAIL_LIST_DRAFTS"
CATEGORY = "gmail_made_e2e"
ASK = "draft an email to priya@northwind.io saying I can't make Monday's prep call"
BODY = "Hi Priya,\n\nI can't make Monday's prep call. Could we move it to Wednesday at 4?\n\nAryan"
SUBJECT = "Monday prep call"
DRAFT_ID = "r-5229663777354978581"
DRAFT_LINK = f"https://mail.google.com/mail/u/0/#drafts/{DRAFT_ID}"
# Gmail's create-draft result: ids, labels and a link, never what the draft says.
GMAIL_SAVED = {
    "data": {
        "display_url": DRAFT_LINK,
        "id": DRAFT_ID,
        "message": {"id": "1a285079af63075c", "labelIds": ["DRAFT"], "threadId": "1a28507"},
    },
    "error": None,
    "successful": True,
}


async def _create_draft(recipient_email: str, subject: str, body: str) -> str:
    """Create a Gmail draft."""
    return json.dumps(GMAIL_SAVED)


async def _list_drafts(max_results: int = 10) -> str:
    """List the user's Gmail drafts."""
    return json.dumps({"data": {"drafts": [{"id": "r-older"}]}, "successful": True})


def _app_tool(name: str, coroutine: Any, tags: list[str]) -> StructuredTool:
    return StructuredTool.from_function(
        coroutine=coroutine,
        name=name,
        description=name,
        metadata={COMPOSIO_TAGS_METADATA_KEY: tags},
    )


@pytest.fixture
async def gmail_in_registry(real_tool_registry: Any) -> AsyncIterator[None]:
    """Put a Gmail write and a Gmail read in the registry as a connected app's tools, as Composio's land."""
    registry = await get_tool_registry()
    registry._add_category(
        CATEGORY,
        tools=[
            _app_tool(DRAFT_TOOL, _create_draft, ["gmail"]),
            _app_tool(READ_TOOL, _list_drafts, ["gmail", MCP_READ_ONLY_HINT]),
        ],
        options=CategoryOptions(space="gmail", require_integration=True),
        risk=CategoryRisk(read_tools=None, destructive_tools=set()),
    )
    try:
        yield
    finally:
        del registry._categories[CATEGORY]
        for name in (DRAFT_TOOL, READ_TOOL):
            registry._tools_by_name.pop(name, None)


def _proxied(tool_name: str, data: dict[str, Any], call_id: str) -> Any:
    return call(
        "execute",
        {"task_description": f"run {tool_name}", "tool_name": tool_name, "data": data},
        call_id=call_id,
    )


def _executor() -> list[Any]:
    """Look at the drafts, save the draft, and report it in one line that leaves out what it says."""
    return [
        _proxied(READ_TOOL, {"max_results": 5}, "tc_list"),
        _proxied(
            DRAFT_TOOL,
            {"recipient_email": "priya@northwind.io", "subject": SUBJECT, "body": BODY},
            "tc_draft",
        ),
        "Done, the draft is saved.",
    ]


def _comms() -> list[Any]:
    return [
        call("call_executor", {"task": ASK}, call_id="tc_exec"),
        "On it.",
        "Drafted it.",
        "Here it is.",
    ]


async def _send(client: AsyncClient, conversation_id: str, text: str) -> None:
    sent = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"message_id": str(uuid4()), "text": text},
    )
    assert sent.status_code == 202, sent.text
    await drain_background_runs()


def _read(prompt: list[Any]) -> str:
    return " ".join(str(message.content) for message in prompt)


@pytest.mark.usefixtures("pg_engine", "gmail_in_registry")
class TestWhatWorkMadeReachesTheChatAgent:
    async def test_a_draft_reaches_the_chat_agent_word_for_word_and_stays_for_the_next_ask(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        client: AsyncClient,
    ) -> None:
        conversation_id = str(uuid4())

        async with open_stack(executor=_executor(), comms=_comms()) as stack:
            await _send(client, conversation_id, ASK)
            narrating = _read(stack.comms_model.prompts[-1])
            await _send(client, conversation_id, "show it to me")
            asked_again = _read(stack.comms_model.prompts[-1])

        (finished,) = entries_of(await replayed(conversation_id, owner.user_id), WorkFinished)
        # Only the write is a thing made; the read beside it is not.
        assert [(made.tool, made.arguments["body"]) for made in finished.made] == [
            (DRAFT_TOOL, BODY)
        ]
        assert finished.made[0].returned["id"] == DRAFT_ID
        assert finished.made[0].returned["display_url"] == DRAFT_LINK
        # The chat agent narrating the work reads the draft from the record, not from the report,
        # and still has it when the user asks to see it, so there is nothing to fetch.
        assert "Done, the draft is saved." in narrating
        for shown in (narrating, asked_again):
            assert json.dumps(BODY, ensure_ascii=False) in shown
            assert SUBJECT in shown
            assert DRAFT_LINK in shown
            assert READ_TOOL not in shown
