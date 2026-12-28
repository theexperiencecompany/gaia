"""What a run made in the user's apps, read from its own successful calls."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import JsonValue
import pytest

from app.agents.core.work_made import made_in_apps, returned_ids_and_links
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.connectors import RUN_CONNECTOR_TOOL
from app.constants.conversation import MADE_ARGUMENT_TEXT_LIMIT, MADE_ARGUMENT_TEXT_TRIMMED
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY, HIL_STATUS_KWARG, MCP_READ_ONLY_HINT
from app.models.conversation_log_models import MadeInApp
from app.override.langgraph_bigtool.utils import State
from tests.connector_factories import make_connector_doc, make_connector_spec, stored_connectors

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
DRAFT = "GMAIL_CREATE_EMAIL_DRAFT"
LIST = "GMAIL_LIST_DRAFTS"
EVENT = "GOOGLECALENDAR_CREATE_EVENT"
GAIA_TOOL = "create_todo"
SAVED = json.dumps(
    {
        "data": {
            "id": "r-1",
            "display_url": "https://mail.google.com/#drafts/r-1",
            "message": {"id": "m-1", "threadId": "t-1", "labelIds": ["DRAFT"]},
        },
        "successful": True,
        "error": None,
    }
)


async def _noop() -> str:
    return "ok"


def _tool(name: str, tags: list[str]) -> BaseTool:
    return StructuredTool.from_function(
        coroutine=_noop, name=name, description=name, metadata={COMPOSIO_TAGS_METADATA_KEY: tags}
    )


RESOLVED = {
    DRAFT: ResolvedTool(DRAFT, _tool(DRAFT, ["gmail"]), is_integration=True),
    EVENT: ResolvedTool(EVENT, _tool(EVENT, ["googlecalendar"]), is_integration=True),
    LIST: ResolvedTool(LIST, _tool(LIST, ["gmail", MCP_READ_ONLY_HINT]), is_integration=True),
    RUN_CONNECTOR_TOOL: ResolvedTool(
        RUN_CONNECTOR_TOOL, _tool(RUN_CONNECTOR_TOOL, []), is_integration=True
    ),
    GAIA_TOOL: ResolvedTool(GAIA_TOOL, _tool(GAIA_TOOL, []), is_integration=False),
}


def _ran(
    name: str, args: dict[str, Any], call_id: str, result: str = "ok", *, error: bool = False
) -> list[AnyMessage]:
    return [
        AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}]),
        ToolMessage(
            content=result, tool_call_id=call_id, name=name, status="error" if error else "success"
        ),
    ]


def _proxied(tool_name: str, data: dict[str, Any], call_id: str, result: str) -> list[AnyMessage]:
    args = {"task_description": "run it", "tool_name": tool_name, "data": data}
    return _ran(EXECUTE_TOOL_NAME, args, call_id, result)


async def _made(*turns: list[AnyMessage]) -> tuple[MadeInApp, ...]:
    messages: list[AnyMessage] = [HumanMessage(content="draft priya a note and book friday")]
    messages += [message for turn in turns for message in turn]
    # An MCP tool resolves per user, so the lookup must name the run's user.
    resolve = AsyncMock(
        side_effect=lambda user, name: RESOLVED.get(name) if user == USER_ID else None
    )
    with patch("app.agents.core.work_made.resolve_tool", resolve):
        return await made_in_apps(USER_ID, State(messages=messages))


def _held_back(name: str, args: dict[str, Any], call_id: str, status: str) -> list[AnyMessage]:
    return [
        AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}]),
        ToolMessage(
            content=f"{status.upper()} {call_id}: the gate answered",
            tool_call_id=call_id,
            name=name,
            status="success",
            additional_kwargs={HIL_STATUS_KWARG: status},
        ),
    ]


class TestMadeInApps:
    @pytest.mark.parametrize("status", ["pending", "denied"])
    async def test_a_write_the_gate_held_back_is_not_recorded_as_made(self, status: str) -> None:
        """Regression: a draft waiting on approval, or refused, was handed off as made."""
        held = _held_back(DRAFT, {"subject": "Monday"}, "c1", status)

        assert await _made(held) == ()

    async def test_an_app_write_is_recorded_with_what_it_sent_and_the_ids_and_links_returned(
        self,
    ) -> None:
        body: dict[str, JsonValue] = {
            "recipient_email": "priya@northwind.io",
            "subject": "Monday",
            "body": "Can't.",
        }

        made = await _made(_proxied(DRAFT, body, "c1", SAVED))

        assert made == (
            MadeInApp(
                tool=DRAFT,
                arguments=body,
                returned={
                    "id": "r-1",
                    "display_url": "https://mail.google.com/#drafts/r-1",
                    "message.id": "m-1",
                    "message.threadId": "t-1",
                },
            ),
        )

    async def test_reads_gaias_own_tools_unknown_names_and_failed_calls_make_nothing(
        self,
    ) -> None:
        made = await _made(
            _proxied(LIST, {"max_results": 5}, "c1", SAVED),
            _ran(GAIA_TOOL, {"title": "visa"}, "c2", SAVED),
            _ran("NOT_A_TOOL", {}, "c3", SAVED),
            _ran(EVENT, {"summary": "Board review"}, "c4", "rate limited", error=True),
        )

        assert made == ()

    @pytest.mark.parametrize(
        ("argv", "result", "recorded"),
        [
            pytest.param(["POST", "/emails"], '{"ok": true}', True, id="a write that worked"),
            pytest.param(["GET", "/domains"], '{"ok": true}', False, id="a read"),
            pytest.param(["POST", "/emails"], '{"ok": false}', False, id="a write that failed"),
            pytest.param(
                ["POST", "/emails"], "Resend needs to be connected.", False, id="never connected"
            ),
            pytest.param([], '{"ok": true}', False, id="a call nothing could run"),
        ],
    )
    async def test_a_connector_call_is_made_only_when_it_wrote_and_worked(
        self, argv: list[str], result: str, recorded: bool
    ) -> None:
        """Regression: asking for a connect was handed off as a thing made in the app."""
        args: dict[str, JsonValue] = {"connector_id": "conn-1", "argv": list(argv)}
        doc = make_connector_doc("conn-1", USER_ID, make_connector_spec("rest"))

        with stored_connectors(doc):
            made = await _made(_ran(RUN_CONNECTOR_TOOL, args, "c1", result))

        expected = (MadeInApp(tool=RUN_CONNECTOR_TOOL, arguments=args, returned={}),)
        assert made == (expected if recorded else ())

    async def test_a_write_after_a_connector_read_is_still_recorded(self) -> None:
        read = {"connector_id": "conn-1", "argv": ["GET", "/domains"]}
        doc = make_connector_doc("conn-1", USER_ID, make_connector_spec("rest"))

        with stored_connectors(doc):
            made = await _made(
                _ran(RUN_CONNECTOR_TOOL, read, "c1", '{"ok": true}'),
                _ran(DRAFT, {"subject": "Monday"}, "c2", SAVED),
            )

        assert [thing.tool for thing in made] == [DRAFT]

    async def test_every_write_is_kept_in_the_order_it_ran_past_the_reads_between(self) -> None:
        made = await _made(
            _ran(EVENT, {"summary": "Board review"}, "c1", "{}"),
            _proxied(LIST, {"max_results": 5}, "c2", SAVED),
            _proxied(DRAFT, {"subject": "Monday"}, "c3", SAVED),
        )

        assert [thing.tool for thing in made] == [EVENT, DRAFT]

    async def test_a_text_argument_too_long_to_show_is_cut_and_says_by_how_much(self) -> None:
        long = "x" * (MADE_ARGUMENT_TEXT_LIMIT + 7)

        (made,) = await _made(_ran(DRAFT, {"body": long, "subject": "Hi"}, "c1", SAVED))

        assert made.arguments == {
            "body": "x" * MADE_ARGUMENT_TEXT_LIMIT + MADE_ARGUMENT_TEXT_TRIMMED.format(count=7),
            "subject": "Hi",
        }

    async def test_a_text_argument_at_the_limit_is_kept_whole(self) -> None:
        exact = "x" * MADE_ARGUMENT_TEXT_LIMIT

        (made,) = await _made(_ran(DRAFT, {"body": exact}, "c1", SAVED))

        assert made.arguments == {"body": exact}


class TestReturnedIdsAndLinks:
    def test_ids_by_any_naming_and_links_by_value_each_once(self) -> None:
        result = {
            "id": "e-1",
            "htmlLink": "https://calendar.google.com/e-1",
            "calendar_id": "primary",
            "creator": {"email": "me@x.io", "self": True},
            "attendees": [{"id": 7, "responseStatus": "needsAction"}],
            "paid": "no",
            "ID": "E-1",
            "copy": "https://calendar.google.com/e-1",
            "insecure": "http://example.com/e-1",
            "etag": "abc",
        }

        assert returned_ids_and_links(json.dumps(result)) == {
            "id": "e-1",
            "htmlLink": "https://calendar.google.com/e-1",
            "calendar_id": "primary",
            "attendees.0.id": "7",
            "ID": "E-1",
            "insecure": "http://example.com/e-1",
        }

    def test_a_top_level_list_is_walked_by_index(self) -> None:
        assert returned_ids_and_links(json.dumps([{"id": "a"}, {"id": "b"}])) == {
            "0.id": "a",
            "1.id": "b",
        }

    def test_a_boolean_is_no_id(self) -> None:
        assert returned_ids_and_links(json.dumps({"id": True, "draft_id": False})) == {}

    def test_a_document_followed_by_a_middleware_note_keeps_its_ids(self) -> None:
        """Regression: an MCP result with a note after its JSON lost the created item's id and link."""
        result = json.dumps({"id": "d1"}) + "\n\nNote: 2 more results were hidden."

        assert returned_ids_and_links(result) == {"id": "d1"}

    def test_a_result_that_is_not_json_returns_nothing(self) -> None:
        assert returned_ids_and_links("Draft saved.") == {}
