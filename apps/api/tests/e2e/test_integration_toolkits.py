"""The four headline toolkits (gmail, googlecalendar, github, slack) through real tool bodies.

Asserts the shape each tool returns, because the model reads it: a raw provider payload
instead of the curated view raises nothing and costs ~40x the tokens.
Seams stubbed so nothing reaches the network (plan §2.8):
A proxy (gmail, most calendar) — proxy_client._get_composio; everything above it is real.
B hosted execute (github, slack, calendar gather-context) — execute_tool patched at EACH
importing module; patching context_utils.execute_tool silently no-ops and hits the network.
C dispatch — CustomTool.__get_auth_credentials' connected_accounts.list (in depth in
test_composio_custom_tools.py). Calendar also patches calendar_service's preference reads on
the module (the tool holds the module); get_calendar_metadata_map runs for real via A.
Tools run in a real compiled LangGraph run, so get_config() and get_stream_writer() are genuine.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import importlib
import json
import os
from pathlib import Path
import threading
from typing import Any, BinaryIO, cast
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from composio import Composio
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool as lc_tool
from langgraph.graph import END, START
from langgraph.store.memory import InMemoryStore
from langgraph.types import StreamMode
import pytest
from typing_extensions import TypedDict

from app.agents.core.graph_builder.build_graph import (
    EXECUTOR_INITIAL_TOOL_IDS,
    build_executor_graph,
)
from app.agents.tools.coding.query_json_tool import query_json
from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.agents.tools.execute.execute_tool import build_execute_tool
from app.agents.tools.execute.resolver import ResolvedTool
from app.agents.tools.todo_tools import TODO_TOOL_NAMES
from app.agents.workspace.offload import read_offload
from app.constants.agents import TOOL_RESULT_FETCHED_AT_KEY
from app.constants.integrations import IntegrationStatus
from app.db.redis import redis_cache
from app.models.integration_models import (
    IntegrationAccount,
    IntegrationAccountStatus,
    UserIntegrationDocument,
)
from app.models.user_models import UserDocument
from app.services.composio.custom_tools.registry import CustomToolsRegistry
from app.services.composio.langchain_composio_service import ComposioClient
from app.utils.concurrency import capture_running_loop
from app.utils.errors import AppError
from tests._harness.worker_redis import worker_redis
from tests.helpers import BindableToolsFakeModel, state_graph
from tests.integration_account_factories import EXPIRED_AT

# Imported for its side effect: app.patches installs the custom-tool schema
# patches at import time, and the contracts asserted below depend on them.
importlib.import_module("app.patches")

pytestmark = pytest.mark.e2e

USER = "user-1"
# The executor's own user id: analytics only accepts an ObjectId.
USER_OBJECT_ID = "65a1b2c3d4e5f60718293a4b"
HOME_TZ = "Asia/Kolkata"
PROXY_SEAM = "app.services.composio.proxy_client._get_composio"


@pytest.fixture(scope="module")
def composio_client() -> Composio:
    client = cast(
        "ComposioClient",
        Composio(api_key="test-key-not-real"),  # pragma: allowlist secret
    )
    CustomToolsRegistry().initialize(client)
    return client


@pytest.fixture(scope="module")
def tools(composio_client: Composio) -> dict[str, Any]:
    return composio_client.tools._custom_tools.custom_tools_registry


ACCOUNT_ID = "connected-account-1"


def _accounts_record(
    status: IntegrationAccountStatus = IntegrationStatus.CONNECTED,
) -> UserIntegrationDocument:
    return UserIntegrationDocument(
        user_id=USER,
        integration_id="any",
        status=IntegrationStatus.CONNECTED
        if status == IntegrationStatus.CONNECTED
        else IntegrationStatus.EXPIRED,
        accounts=[
            IntegrationAccount(
                id=ACCOUNT_ID,
                connected_account_id=ACCOUNT_ID,
                label="me",
                expired_at=None if status == IntegrationStatus.CONNECTED else EXPIRED_AT,
            )
        ],
        primary_account_id=ACCOUNT_ID,
    )


@pytest.fixture(autouse=True)
def account_record() -> Any:
    """Pin the user's account record; the real primary-account resolution behind the proxy reads it."""
    with patch(
        "app.services.integrations.integration_accounts.user_integration_repository.get_for_user",
        AsyncMock(return_value=_accounts_record()),
    ) as lookup:
        yield lookup


@pytest.fixture
def server_loop(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give the sync tool bodies the one server loop production gives them, not a fresh loop per call.

    A fresh loop per call strands the pooled Redis client's connection on a loop that has closed.
    """
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    async def on_loop(coro: Any) -> Any:
        return await coro

    def run(coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(on_loop(coro), loop).result()

    async def capture() -> None:
        capture_running_loop()

    client = None
    try:
        run(capture())
        if os.environ.get("USE_REAL_SERVICES") == "1":
            client = worker_redis()
            monkeypatch.setattr(redis_cache, "redis", client)
        yield
    finally:
        try:
            if client is not None:
                run(client.aclose())
        finally:
            loop.call_soon_threadsafe(loop.stop)
            thread.join()
            loop.close()


# =============================================================================
# Harness
# =============================================================================


class _GraphState(TypedDict, total=False):
    result: Any


def run_in_graph(
    call: Any, configurable: dict[str, Any] | None = None
) -> tuple[Any, list[dict[str, Any]]]:
    """Run call inside a real compiled LangGraph run.

    Returns (result, streamed) where streamed is everything the tool
    pushed to the custom stream — the email / calendar cards the chat renders.
    A bare call would make get_stream_writer() raise and get_config()
    fall back to UTC, so the timezone and card behaviour would go untested.
    """
    graph = state_graph(_GraphState)
    graph.add_node("tool", lambda state: {"result": call()})
    graph.add_edge(START, "tool")
    graph.add_edge("tool", END)

    streamed: list[dict[str, Any]] = []
    final: dict[str, Any] = {}
    modes: list[StreamMode] = ["custom", "values"]
    config: RunnableConfig = {"configurable": configurable or {}}
    # One cast: langgraph's overloads can't bind an empty ``total=False``
    # TypedDict to ``StateT``, and a multi-mode stream yields ``(mode, chunk)``
    # tuples its stubs type as a union. Neither changes what runs.
    parts = cast("Any", graph.compile()).stream({}, config=config, stream_mode=modes)
    for mode, chunk in parts:
        if mode == "custom":
            streamed.append(chunk)
        else:
            final = chunk
    return final["result"], streamed


def stub_auth(tool: Any, user_id: str = USER) -> Any:
    """Seam C: the per-invocation connected_accounts.list for credentials."""
    return patch.object(
        tool,
        "_CustomTool__get_auth_credentials",
        MagicMock(return_value={"user_id": user_id}),
    )


class FakeProxyResponse:
    """What composio.tools.proxy hands back: provider status, body, headers."""

    def __init__(self, data: Any, status: int = 200, headers: dict[str, Any] | None = None) -> None:
        self.status = status
        self.data = data
        self.headers = headers or {}


def fake_composio(proxy: Any) -> MagicMock:
    """Build a stand-in Composio SDK client for seam A.

    Everything in proxy_client above the SDK call still runs for real.
    """
    client = MagicMock()
    client.tools.proxy.side_effect = proxy
    return client


def query_params(proxy_kwargs: dict[str, Any]) -> dict[str, str]:
    """Extract the query string the proxy was asked to send, as a dict."""
    return {
        p["name"]: p["value"] for p in proxy_kwargs.get("parameters", []) if p["type"] == "query"
    }


def gmail_message(message_id: str, *, body: str = "Invoice #42 is attached") -> dict[str, Any]:
    """Build a raw Gmail users.messages.get payload, MIME tree and all."""
    return {
        "id": message_id,
        "threadId": f"thread-{message_id}",
        "snippet": f"snippet for {message_id}",
        "labelIds": ["INBOX", "UNREAD"],
        "internalDate": "1785000000000",
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "Subject", "value": f"Subject {message_id}"},
                {"name": "From", "value": "billing@github.com"},
                {"name": "To", "value": "me@gaia.dev"},
                {"name": "Date", "value": "Mon, 3 Aug 2026 10:00:00 +0000"},
            ],
            "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()},
        },
    }


# =============================================================================
# GMAIL — seam A (proxy)
# =============================================================================


class TestGmailFetchMessages:
    def test_an_inbox_comes_back_curated_not_as_raw_gmail_json(self, tools):
        tool = tools["GMAIL_FETCH_MESSAGES"]

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            if kwargs["endpoint"].endswith("/messages"):
                return FakeProxyResponse({"messages": [{"id": "m1"}], "resultSizeEstimate": 1})
            return FakeProxyResponse(gmail_message(kwargs["endpoint"].rsplit("/", 1)[1]))

        called_at = int(datetime.now(UTC).timestamp())
        with stub_auth(tool), patch(PROXY_SEAM, return_value=fake_composio(proxy)):
            result, streamed = run_in_graph(
                lambda: tool.invoke_trusted(user_id=USER, request_kwargs={"query": "in:inbox"})
            )
        returned_at = int(datetime.now(UTC).timestamp())

        assert set(result) == {TOOL_RESULT_FETCHED_AT_KEY, "fetched_count", "truncated", "messages"}
        fetched_at = result[TOOL_RESULT_FETCHED_AT_KEY]
        assert type(fetched_at) is int
        assert called_at <= fetched_at <= returned_at
        message = result["messages"][0]
        assert message == {
            "id": "m1",
            "threadId": "thread-m1",
            "from": "billing@github.com",
            "to": "me@gaia.dev",
            "subject": "Subject m1",
            "snippet": "snippet for m1",
            "time": "Mon, 03 Aug 2026 10:00:00 +0000",
            "isRead": False,
            "labels": ["INBOX", "UNREAD"],
        }
        assert streamed == [
            {
                "email_fetch_data": [
                    {
                        "from": "billing@github.com",
                        "subject": "Subject m1",
                        "time": "Mon, 03 Aug 2026 10:00:00 +0000",
                        "thread_id": "thread-m1",
                        "id": "m1",
                    }
                ],
            }
        ], "the inbox card the chat renders never reached the stream"

    def test_a_timeframe_is_resolved_in_the_users_home_timezone(self, tools):
        tool = tools["GMAIL_FETCH_MESSAGES"]
        sent: list[dict[str, str]] = []

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            if kwargs["endpoint"].endswith("/messages"):
                sent.append(query_params(kwargs))
                return FakeProxyResponse({"messages": [], "resultSizeEstimate": 0})
            raise AssertionError("no message fetch expected")

        with stub_auth(tool), patch(PROXY_SEAM, return_value=fake_composio(proxy)):
            run_in_graph(
                lambda: tool.invoke_trusted(
                    user_id=USER,
                    request_kwargs={"timeframe": "today", "query": "is:unread"},
                ),
                {"user_timezone": HOME_TZ},
            )

        today = datetime.now(ZoneInfo(HOME_TZ)).date()
        tomorrow = today + timedelta(days=1)
        expected = f"after:{today:%Y/%m/%d} before:{tomorrow:%Y/%m/%d} is:unread"
        assert sent[0]["q"] == expected

    def test_two_users_a_day_apart_are_served_different_days(self, tools):
        """Kiritimati (UTC+14) and Baker Island (UTC-12) are 26 hours apart, so their local dates always differ."""
        tool = tools["GMAIL_FETCH_MESSAGES"]
        sent: list[str] = []

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            sent.append(query_params(kwargs)["q"])
            return FakeProxyResponse({"messages": [], "resultSizeEstimate": 0})

        for zone in ("Pacific/Kiritimati", "Etc/GMT+12"):
            with stub_auth(tool), patch(PROXY_SEAM, return_value=fake_composio(proxy)):
                run_in_graph(
                    lambda: tool.invoke_trusted(
                        user_id=USER, request_kwargs={"timeframe": "today"}
                    ),
                    {"user_timezone": zone},
                )

        assert sent[0] != sent[1]

    def test_pagination_keeps_going_past_the_first_page(self, tools):
        tool = tools["GMAIL_FETCH_MESSAGES"]
        tokens: list[str | None] = []

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            endpoint = kwargs["endpoint"]
            if endpoint.endswith("/messages"):
                token = query_params(kwargs).get("pageToken")
                tokens.append(token)
                if token is None:
                    return FakeProxyResponse(
                        {
                            "messages": [{"id": "m1"}, {"id": "m2"}],
                            "nextPageToken": "PAGE-2",
                            "resultSizeEstimate": 4,
                        }
                    )
                return FakeProxyResponse({"messages": [{"id": "m3"}, {"id": "m4"}]})
            return FakeProxyResponse(gmail_message(endpoint.rsplit("/", 1)[1]))

        with stub_auth(tool), patch(PROXY_SEAM, return_value=fake_composio(proxy)):
            result, _ = run_in_graph(
                lambda: tool.invoke_trusted(
                    user_id=USER, request_kwargs={"query": "in:inbox", "per_page": 2}
                )
            )

        assert tokens == [None, "PAGE-2"]
        assert [m["id"] for m in result["messages"]] == ["m1", "m2", "m3", "m4"]
        assert result["fetched_count"] == 4
        assert result["truncated"] is False

    def test_hitting_the_cap_is_reported_as_truncated(self, tools):
        tool = tools["GMAIL_FETCH_MESSAGES"]

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            endpoint = kwargs["endpoint"]
            if endpoint.endswith("/messages"):
                if query_params(kwargs).get("pageToken") is None:
                    return FakeProxyResponse(
                        {
                            "messages": [{"id": "m1"}, {"id": "m2"}],
                            "nextPageToken": "PAGE-2",
                            "resultSizeEstimate": 4,
                        }
                    )
                return FakeProxyResponse({"messages": [{"id": "m3"}, {"id": "m4"}]})
            return FakeProxyResponse(gmail_message(endpoint.rsplit("/", 1)[1]))

        with stub_auth(tool), patch(PROXY_SEAM, return_value=fake_composio(proxy)):
            result, _ = run_in_graph(
                lambda: tool.invoke_trusted(
                    user_id=USER,
                    request_kwargs={"query": "in:inbox", "per_page": 2, "max_messages": 3},
                )
            )

        assert result["fetched_count"] == 3
        assert result["truncated"] is True

    def test_a_large_inbox_comes_back_whole_for_compaction_to_file(self, tools):
        """Past 50 messages every field comes back, body included, since a body query against the file compaction writes would otherwise silently find nothing."""
        tool = tools["GMAIL_FETCH_MESSAGES"]

        with stub_auth(tool), patch(PROXY_SEAM, return_value=fake_composio(large_inbox_proxy)):
            result, streamed = run_in_graph(
                lambda: tool.invoke_trusted(user_id=USER, request_kwargs={"query": "in:inbox"})
            )

        assert result["fetched_count"] == LARGE_INBOX_SIZE
        assert len(result["messages"]) == LARGE_INBOX_SIZE
        assert result["messages"][0]["body"] == "Invoice #42 is attached"
        assert "__offload__" not in result
        assert streamed == [], "a result headed for a file must not also render the inbox card"


LARGE_INBOX_SIZE = 61


def large_inbox_proxy(**kwargs: Any) -> FakeProxyResponse:
    """Answer the Gmail list and get calls for an inbox of LARGE_INBOX_SIZE billing emails."""
    endpoint = kwargs["endpoint"]
    if endpoint.endswith("/messages"):
        ids = [f"m{i}" for i in range(LARGE_INBOX_SIZE)]
        return FakeProxyResponse(
            {"messages": [{"id": i} for i in ids], "resultSizeEstimate": len(ids)}
        )
    return FakeProxyResponse(gmail_message(endpoint.rsplit("/", 1)[1]))


class _InboxAgent(BindableToolsFakeModel):
    """Scripted executor: fetch the inbox through execute, then query the file it was saved to."""

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._reply(messages))])

    def _reply(self, messages: list[BaseMessage]) -> AIMessage:
        if isinstance(messages[0], SystemMessage) and "compress tool outputs" in messages[0].text:
            return AIMessage(content=f"{LARGE_INBOX_SIZE} billing emails from GitHub")
        replies = [m for m in messages if isinstance(m, ToolMessage)]
        if not replies:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "execute",
                        "args": {
                            "task_description": "Reading the inbox",
                            "tool_name": "GMAIL_FETCH_MESSAGES",
                            "data": {"query": "in:inbox"},
                        },
                        "id": "fetch",
                    }
                ],
            )
        offload = read_offload(replies[0])
        if len(replies) == 1 and offload is not None:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "query_json",
                        "args": {
                            "path": offload["path"],
                            "where": [{"field": "id", "op": "equals", "value": "m7"}],
                            "fields": ["subject", "body"],
                        },
                        "id": "query",
                    }
                ],
            )
        return AIMessage(content="done")


def _stub_tool(name: str) -> BaseTool:
    async def _stub(query: str = "") -> str:
        return f"stub:{name}"

    _stub.__name__ = name
    _stub.__doc__ = f"Stub for {name}."
    return lc_tool(_stub)


def _composio_tool(name: str) -> ResolvedTool:
    return ResolvedTool(name, _stub_tool(name), is_integration=True, exposed=True)


class TestGmailFetchThroughTheExecutor:
    """The real executor graph and middleware stack, a scripted model, the real Gmail tool body.

    Faked: the model, the tool store/checkpointer, workspace storage (a tmp dir)
    and dispatch's resolution, which here runs the Gmail custom tool through
    Composio's own custom-tool execution so the result keeps its real envelope.
    """

    async def test_a_large_inbox_is_filed_as_records_the_agent_can_query(
        self, composio_client, tools, tmp_path
    ):
        stored: dict[str, Path] = {}

        async def fake_write(
            *, user_id: str, conversation_id: str, relative_path: str, content: str
        ) -> tuple[Path, str]:
            host = tmp_path / Path(relative_path).name
            host.write_text(content)
            stored[Path(relative_path).name] = host
            return host, f"/workspace/sessions/{conversation_id}/{relative_path}"

        def fake_open(user_id: str, rel: str) -> BinaryIO:
            return stored[Path(rel).name].open("rb")

        async def dispatch(**kwargs: Any) -> ToolExecutionResult:
            envelope = await asyncio.to_thread(
                composio_client.tools._execute_custom_tool,
                slug=kwargs["tool_name"],
                arguments=kwargs["data"],
                user_id=USER,
            )
            return ToolExecutionResult(ok=True, resolved_name=kwargs["tool_name"], output=envelope)

        injected_by_graph = {"handoff", "activate_integration"} | TODO_TOOL_NAMES
        tool_dict: dict[str, BaseTool] = {
            name: _stub_tool(name)
            for name in EXECUTOR_INITIAL_TOOL_IDS
            if name not in injected_by_graph
        }
        tool_dict["execute"] = build_execute_tool()
        tool_dict["query_json"] = query_json
        registry = MagicMock()
        registry.get_tool_dict.return_value = tool_dict

        async def no_retrieval(store, config, query=None, exact_tool_names=None):
            """Bind nothing: what the offload binds is the subject here."""
            return {"tools_to_bind": [], "response": []}

        build = "app.agents.core.graph_builder.build_graph"
        served = AsyncMock(return_value=_composio_tool("GMAIL_FETCH_MESSAGES"))
        with (
            stub_auth(tools["GMAIL_FETCH_MESSAGES"]),
            patch(PROXY_SEAM, return_value=fake_composio(large_inbox_proxy)),
            patch("app.agents.tools.execute.execute_tool.dispatch_tool", dispatch),
            patch("app.agents.middleware.compaction.write_session_file", fake_write),
            patch("app.agents.tools.coding.query_json_tool.open_user_file", fake_open),
            patch(f"{build}.get_tool_registry", AsyncMock(return_value=registry)),
            patch(f"{build}.get_catalog_store", AsyncMock(return_value=InMemoryStore())),
            patch(f"{build}.get_retrieve_tools_function", return_value=no_retrieval),
            patch(f"{build}.get_checkpointer_manager", AsyncMock(return_value=None)),
            # The gate reads the live tool behind the slug, which Composio's catalog would serve.
            patch("app.services.hil.policy.resolve_tool", served),
            patch("app.services.hil.stamps.resolve_tool", served),
            # The classifier needs Postgres and an LLM; reading the inbox is not destructive.
            patch(
                "app.services.hil.classification.destructive_source", AsyncMock(return_value=None)
            ),
        ):
            model = _InboxAgent(responses=[])
            async with build_executor_graph(chat_llm=model, in_memory_checkpointer=True) as graph:
                result = await graph.ainvoke(
                    {"messages": [HumanMessage(content="what is in my inbox?")]},
                    # A real run carries its stream and conversation; the approval gate refuses one without.
                    config={
                        "configurable": {
                            "thread_id": str(uuid4()),
                            "user_id": USER_OBJECT_ID,
                            "stream_id": "inbox-stream",
                            "conversation_id": "inbox-conversation",
                        }
                    },
                )

        replies = {m.tool_call_id: m for m in result["messages"] if isinstance(m, ToolMessage)}
        fetched = replies["fetch"]
        offload = read_offload(fetched)
        assert offload is not None, f"the large inbox stayed in context: {fetched.text[:300]}"
        assert (offload["fmt"], offload["producer"]) == ("jsonl", "GMAIL_FETCH_MESSAGES")
        assert "__offload__" not in fetched.text
        lines = stored[Path(offload["path"]).name].read_text().splitlines()
        assert len(lines) == LARGE_INBOX_SIZE, "the file holds the envelope, not the messages"
        assert {"query_json", "grep"} <= set(result["selected_tool_ids"])

        queried = replies["query"]
        assert "is not bound" not in queried.text, queried.text
        assert json.loads(queried.text) == {
            "subject": "Subject m7",
            "body": "Invoice #42 is attached",
        }


class TestGmailMutations:
    def test_a_half_failed_bulk_mark_as_read_does_not_report_success(self, tools):
        """Gmail caps batchModify at 1000 ids, so marking 1500 as read is two calls."""
        tool = tools["GMAIL_MARK_AS_READ"]
        calls = 0

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("Gmail quota exceeded")
            return FakeProxyResponse({})

        with stub_auth(tool), patch(PROXY_SEAM, return_value=fake_composio(proxy)):
            result = tool.invoke_trusted(
                user_id=USER,
                request_kwargs={"message_ids": [f"m{i}" for i in range(1500)]},
            )

        assert result["modified_count"] == 1000
        assert result["failed_count"] == 500
        assert result["partial"] is True
        assert "quota exceeded" in result["error"]

    def test_the_first_batch_failing_outright_is_raised_not_swallowed(self, tools):
        tool = tools["GMAIL_ARCHIVE_EMAIL"]

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            raise RuntimeError("Gmail is down")

        with (
            stub_auth(tool),
            patch(PROXY_SEAM, return_value=fake_composio(proxy)),
            pytest.raises(AppError, match="tools.proxy failed"),
        ):
            tool.invoke_trusted(user_id=USER, request_kwargs={"message_ids": ["m1"]})


class TestGmailConnectionErrors:
    def test_a_disconnected_gmail_tells_the_user_to_reconnect_not_to_log_in(
        self, tools, account_record
    ):
        """403, never 401 — the web client's axios interceptor treats 401 as session expiry and pops the login modal on an already-logged-in user."""
        tool = tools["GMAIL_GET_UNREAD_COUNT"]
        account_record.return_value = _accounts_record(IntegrationStatus.EXPIRED)
        client = fake_composio(lambda **kwargs: FakeProxyResponse({}))

        with stub_auth(tool), patch(PROXY_SEAM, return_value=client):
            with pytest.raises(AppError) as excinfo:
                tool.invoke_trusted(user_id=USER, request_kwargs={})

        assert excinfo.value.status_code == 403
        assert excinfo.value.code == "INTEGRATION_NOT_CONNECTED"

    def test_the_gmail_proxy_acts_as_the_users_primary_gmail_account(self, tools, account_record):
        tool = tools["GMAIL_GET_UNREAD_COUNT"]
        client = fake_composio(
            lambda **kwargs: FakeProxyResponse(
                {"id": "INBOX", "name": "INBOX", "messagesTotal": 120, "messagesUnread": 7}
            )
        )

        with stub_auth(tool), patch(PROXY_SEAM, return_value=client):
            result = tool.invoke_trusted(user_id=USER, request_kwargs={})

        account_record.assert_awaited_once_with(USER, "gmail")
        assert client.tools.proxy.call_args.kwargs["connected_account_id"] == ACCOUNT_ID
        assert result["unreadCount"] == 7
        assert result["totalCount"] == 120


# =============================================================================
# GOOGLECALENDAR — calendar_service seam + seam A (proxy)
# =============================================================================


def calendar_events_response(events: list[dict[str, Any]]) -> Any:
    from app.models.calendar_models import CalendarEventsResponse

    return CalendarEventsResponse.model_validate(
        {
            "events": events,
            "selected_calendars": ["primary"],
            "has_more": False,
            "calendars_truncated": [],
        }
    )


def calendar_event(summary: str, start: datetime, end: datetime) -> dict[str, Any]:
    return {
        "id": summary.lower(),
        "summary": summary,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
        "calendarId": "primary",
    }


class TestCalendarDaySummary:
    def test_the_day_is_windowed_in_the_users_timezone(self, tools):
        tool = tools["GOOGLECALENDAR_CUSTOM_GET_DAY_SUMMARY"]
        window: dict[str, Any] = {}
        tz = ZoneInfo(HOME_TZ)

        async def fake_get_calendar_events(**kwargs: Any) -> Any:
            window.update(kwargs)
            return calendar_events_response(
                [
                    calendar_event(
                        "Standup",
                        datetime(2026, 8, 10, 9, 0, tzinfo=tz),
                        datetime(2026, 8, 10, 9, 30, tzinfo=tz),
                    ),
                    calendar_event(
                        "Review",
                        datetime(2026, 8, 10, 23, 0, tzinfo=tz),
                        datetime(2026, 8, 10, 23, 45, tzinfo=tz),
                    ),
                ]
            )

        async def fake_user(user_id: str) -> UserDocument:
            return UserDocument(email="user@example.com", timezone=HOME_TZ)

        async def fake_metadata(user_id: str) -> tuple[dict[str, str], dict[str, str]]:
            return {"primary": "#0b8043"}, {"primary": "Work"}

        with (
            stub_auth(tool),
            patch("app.db.repositories.users.user_repository.get", fake_user),
            patch("app.services.calendar_service.get_calendar_events", fake_get_calendar_events),
            patch("app.services.calendar_service.get_calendar_metadata_map", fake_metadata),
        ):
            result, streamed = run_in_graph(
                lambda: tool.invoke_trusted(user_id=USER, request_kwargs={"date": "2026-08-10"})
            )

        assert window["time_min"] == "2026-08-10T00:00:00+05:30"
        assert window["time_max"] == "2026-08-11T00:00:00+05:30"
        assert result["date"] == "2026-08-10"
        assert result["timezone"] == HOME_TZ
        assert result["busy_hours"] == 1.2  # 30 + 45 minutes
        standup = {
            "summary": "Standup",
            "start_time": "2026-08-10T09:00:00+05:30",
            "end_time": "2026-08-10T09:30:00+05:30",
            "calendar_name": "Work",
        }
        review = {
            "summary": "Review",
            "start_time": "2026-08-10T23:00:00+05:30",
            "end_time": "2026-08-10T23:45:00+05:30",
            "calendar_name": "Work",
        }
        # The agent gets the ids to act on an event with, the card only its colour.
        assert result["events"] == [
            {**standup, "id": "standup", "calendar_id": "primary"},
            {**review, "id": "review", "calendar_id": "primary"},
        ]
        assert streamed == [
            {
                "calendar_fetch_data": [
                    {**standup, "background_color": "#0b8043"},
                    {**review, "background_color": "#0b8043"},
                ]
            }
        ]

    def test_the_next_event_is_one_that_has_not_happened_yet(self, tools):
        tool = tools["GOOGLECALENDAR_CUSTOM_GET_DAY_SUMMARY"]
        tz = ZoneInfo(HOME_TZ)
        now = datetime.now(tz)

        async def fake_get_calendar_events(**kwargs: Any) -> Any:
            return calendar_events_response(
                [
                    calendar_event("Past", now - timedelta(hours=2), now - timedelta(hours=1)),
                    calendar_event("Upcoming", now + timedelta(hours=1), now + timedelta(hours=2)),
                ]
            )

        async def fake_user(user_id: str) -> UserDocument:
            return UserDocument(email="user@example.com", timezone=HOME_TZ)

        async def fake_metadata(user_id: str) -> tuple[dict[str, str], dict[str, str]]:
            return {}, {}

        with (
            stub_auth(tool),
            patch("app.db.repositories.users.user_repository.get", fake_user),
            patch("app.services.calendar_service.get_calendar_events", fake_get_calendar_events),
            patch("app.services.calendar_service.get_calendar_metadata_map", fake_metadata),
        ):
            result, _ = run_in_graph(
                lambda: tool.invoke_trusted(
                    user_id=USER, request_kwargs={"date": now.strftime("%Y-%m-%d")}
                )
            )

        assert result["next_event"] is not None
        assert result["next_event"]["summary"] == "Upcoming"


class TestCalendarGetEvent:
    def test_a_batch_reports_the_fetched_the_missing_and_the_failed_apart(self, tools):
        """Regression noted in the code: dropping errors made a partly-failed batch read as a clean success."""
        tool = tools["GOOGLECALENDAR_CUSTOM_GET_EVENT"]

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            if kwargs["endpoint"].endswith("/events/deleted-one"):
                return FakeProxyResponse({"error": {"message": "Not Found"}}, status=404)
            if kwargs["endpoint"].endswith("/events/broken-one"):
                return FakeProxyResponse({"error": {"message": "Backend Error"}}, status=500)
            return FakeProxyResponse({"id": "standup", "summary": "Standup"})

        with stub_auth(tool), patch(PROXY_SEAM, return_value=fake_composio(proxy)):
            result = tool.invoke_trusted(
                user_id=USER,
                request_kwargs={
                    "events": [
                        {"event_id": "standup", "calendar_id": "primary"},
                        {"event_id": "deleted-one", "calendar_id": "primary"},
                        {"event_id": "broken-one", "calendar_id": "primary"},
                    ]
                },
            )

        assert [e["event_id"] for e in result["events"]] == ["standup"]
        assert result["events"][0]["event"] == {"id": "standup", "summary": "Standup"}
        assert result["not_found"] == [{"event_id": "deleted-one", "calendar_id": "primary"}]
        assert [e["event_id"] for e in result["errors"]] == ["broken-one"]

    def test_a_batch_of_events_that_no_longer_exist_is_a_result_not_a_raise(self, tools):
        tool = tools["GOOGLECALENDAR_CUSTOM_GET_EVENT"]

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            return FakeProxyResponse({"error": {"message": "Not Found"}}, status=404)

        with stub_auth(tool), patch(PROXY_SEAM, return_value=fake_composio(proxy)):
            result = tool.invoke_trusted(
                user_id=USER,
                request_kwargs={"events": [{"event_id": "gone", "calendar_id": "primary"}]},
            )

        assert result == {
            "events": [],
            "not_found": [{"event_id": "gone", "calendar_id": "primary"}],
            "errors": [],
        }

    def test_a_batch_where_every_event_fails_raises(self, tools):
        tool = tools["GOOGLECALENDAR_CUSTOM_GET_EVENT"]

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            return FakeProxyResponse({"error": {"message": "Backend Error"}}, status=500)

        with (
            stub_auth(tool),
            patch(PROXY_SEAM, return_value=fake_composio(proxy)),
            pytest.raises(RuntimeError, match="Failed to get events"),
        ):
            tool.invoke_trusted(
                user_id=USER,
                request_kwargs={"events": [{"event_id": "gone", "calendar_id": "primary"}]},
            )


@pytest.mark.usefixtures("server_loop")
class TestCalendarCreateEvent:
    def test_an_event_is_created_immediately_with_no_draft_step(self, tools):
        """Creation is immediate: the approval card is the confirmation, so there is no draft mode."""
        tool = tools["GOOGLECALENDAR_CUSTOM_CREATE_EVENT"]
        posted: list[dict[str, Any]] = []

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            posted.append(kwargs)
            return FakeProxyResponse(
                {"id": "created-1", "htmlLink": "https://calendar.google.com/e/created-1"}
            )

        async def fake_metadata(user_id: str) -> tuple[dict[str, str], dict[str, str]]:
            return {"primary": "#ff0000"}, {"primary": "Work"}

        with (
            stub_auth(tool),
            patch(PROXY_SEAM, return_value=fake_composio(proxy)),
            patch("app.services.calendar_service.get_calendar_metadata_map", fake_metadata),
        ):
            result, streamed = run_in_graph(
                lambda: tool.invoke_trusted(
                    user_id=USER,
                    request_kwargs={
                        "events": [
                            {
                                "summary": "Dentist",
                                "start_datetime": "2026-08-10T09:00:00+05:30",
                                "end_datetime": "2026-08-10T10:30:00+05:30",
                                "calendar_id": "primary",
                            }
                        ],
                    },
                ),
                {"user_timezone": HOME_TZ},
            )

        assert posted[0]["method"] == "POST"
        assert posted[0]["endpoint"].endswith("/calendars/primary/events")
        assert result["created"] is True
        assert result["created_events"][0]["event_id"] == "created-1"
        assert streamed == [
            {
                "calendar_fetch_data": [
                    {
                        "summary": "Dentist",
                        "start_time": "2026-08-10T09:00:00+05:30",
                        "end_time": "2026-08-10T10:30:00+05:30",
                        "calendar_name": "Work",
                        "background_color": "#ff0000",
                    }
                ]
            }
        ], "the created-event card never reached the chat"

    def test_a_confirmed_event_is_written_with_the_end_the_user_asked_for(self, tools):
        """The end time is sent verbatim — getting it wrong books the wrong slot."""
        tool = tools["GOOGLECALENDAR_CUSTOM_CREATE_EVENT"]
        posted: list[dict[str, Any]] = []

        def proxy(**kwargs: Any) -> FakeProxyResponse:
            posted.append(kwargs)
            return FakeProxyResponse(
                {"id": "created-1", "htmlLink": "https://calendar.google.com/e/created-1"}
            )

        async def fake_metadata(user_id: str) -> tuple[dict[str, str], dict[str, str]]:
            return {"primary": "#ff0000"}, {"primary": "Work"}

        with (
            stub_auth(tool),
            patch(PROXY_SEAM, return_value=fake_composio(proxy)),
            patch("app.services.calendar_service.get_calendar_metadata_map", fake_metadata),
        ):
            result, _ = run_in_graph(
                lambda: tool.invoke_trusted(
                    user_id=USER,
                    request_kwargs={
                        "events": [
                            {
                                "summary": "Dentist",
                                "start_datetime": "2026-08-10T09:00:00+05:30",
                                "end_datetime": "2026-08-10T09:45:00+05:30",
                                "calendar_id": "primary",
                            }
                        ],
                    },
                ),
                {"user_timezone": HOME_TZ},
            )

        assert posted[0]["method"] == "POST"
        assert posted[0]["endpoint"].endswith("/calendars/primary/events")
        assert posted[0]["body"] == {
            "summary": "Dentist",
            "start": {"dateTime": "2026-08-10T09:00:00+05:30"},
            "end": {"dateTime": "2026-08-10T09:45:00+05:30"},
        }
        assert result["created"] is True
        assert result["created_events"][0]["event_id"] == "created-1"
        assert result["errors"] == []


# =============================================================================
# GITHUB — seam B (hosted execute)
# =============================================================================


class TestGithubGatherContext:
    def test_pull_requests_are_split_out_of_the_assigned_issues(self, tools):
        """GitHub's issues endpoint returns PRs as issues too; left mixed in, they're reported as issues."""
        tool = tools["GITHUB_CUSTOM_GATHER_CONTEXT"]

        def fake_execute(name: str, params: dict[str, Any], user_id: str, *a: Any, **k: Any):
            if name == "GITHUB_LIST_ISSUES_ASSIGNED_TO_THE_AUTHENTICATED_USER":
                return {
                    "issues": [
                        {"number": 1, "title": "crash on save"},
                        {"number": 2, "title": "add dark mode", "pull_request": {"url": "u"}},
                    ]
                }
            if name == "GITHUB_SEARCH_GITHUB_ISSUES_AND_PULL_REQUESTS":
                return {"items": [{"number": 3, "title": "review me"}]}
            return {"notifications": [{"id": "n1"}]}

        with (
            stub_auth(tool),
            patch("app.agents.tools.integrations.github_tool.execute_tool", fake_execute),
        ):
            result = tool.invoke_trusted(user_id=USER, request_kwargs={})

        assert set(result) == {
            "assigned_issues",
            "assigned_prs",
            "review_requests",
            "notifications",
        }
        assert [i["number"] for i in result["assigned_issues"]] == [1]
        assert [p["number"] for p in result["assigned_prs"]] == [2]
        assert [r["number"] for r in result["review_requests"]] == [3]
        assert result["notifications"] == [{"id": "n1"}]

    def test_a_failing_review_search_still_returns_the_rest_of_the_snapshot(self, tools):
        """Review search and notifications need scopes a token may not have; one missing scope must not blank the rest of the snapshot."""
        tool = tools["GITHUB_CUSTOM_GATHER_CONTEXT"]

        def fake_execute(name: str, params: dict[str, Any], user_id: str, *a: Any, **k: Any):
            if name == "GITHUB_LIST_ISSUES_ASSIGNED_TO_THE_AUTHENTICATED_USER":
                return {"issues": [{"number": 1, "title": "crash on save"}]}
            raise RuntimeError("403: token is missing the notifications scope")

        with (
            stub_auth(tool),
            patch("app.agents.tools.integrations.github_tool.execute_tool", fake_execute),
        ):
            result = tool.invoke_trusted(user_id=USER, request_kwargs={})

        assert [i["number"] for i in result["assigned_issues"]] == [1]
        assert result["review_requests"] == []
        assert result["notifications"] == []

    def test_the_first_call_failing_is_not_swallowed(self, tools):
        tool = tools["GITHUB_CUSTOM_GATHER_CONTEXT"]

        def fake_execute(name: str, params: dict[str, Any], user_id: str, *a: Any, **k: Any):
            raise RuntimeError("GitHub 502")

        with (
            stub_auth(tool),
            patch("app.agents.tools.integrations.github_tool.execute_tool", fake_execute),
            pytest.raises(RuntimeError, match="GitHub 502"),
        ):
            tool.invoke_trusted(user_id=USER, request_kwargs={})

    def test_every_github_call_carries_the_invoking_user(self, tools):
        tool = tools["GITHUB_CUSTOM_GATHER_CONTEXT"]
        users: list[str] = []

        def fake_execute(name: str, params: dict[str, Any], user_id: str, *a: Any, **k: Any):
            users.append(user_id)
            return {"issues": [], "items": [], "notifications": []}

        with (
            stub_auth(tool, user_id="user-42"),
            patch("app.agents.tools.integrations.github_tool.execute_tool", fake_execute),
        ):
            tool.invoke_trusted(user_id="user-42", request_kwargs={})

        assert len(users) == 3
        assert set(users) == {"user-42"}

    def test_missing_credentials_fail_loudly(self, tools):
        tool = tools["GITHUB_CUSTOM_GATHER_CONTEXT"]

        with (
            patch.object(tool, "_CustomTool__get_auth_credentials", MagicMock(return_value={})),
            patch(
                "app.agents.tools.integrations.github_tool.execute_tool",
                lambda *a, **k: pytest.fail("the body ran without a user id"),
            ),
            pytest.raises(ValueError, match="Missing user_id"),
        ):
            tool.invoke_trusted(user_id=USER, request_kwargs={})


# =============================================================================
# SLACK — seam B (hosted execute)
# =============================================================================


class TestSlackGatherContext:
    def test_a_mention_is_not_also_listed_as_an_ordinary_message(self, tools):
        """Both searches hit the same day, so a mention comes back from each and must not be reported twice."""
        tool = tools["SLACK_CUSTOM_GATHER_CONTEXT"]

        def fake_execute(name: str, params: dict[str, Any], user_id: str, *a: Any, **k: Any):
            if "@me" in params["query"]:
                return {"messages": {"matches": [{"ts": "2", "text": "hey @me"}]}}
            return {
                "messages": {
                    "matches": [
                        {"ts": "1", "text": "deploy is green"},
                        {"ts": "2", "text": "hey @me"},
                    ]
                }
            }

        with (
            stub_auth(tool),
            patch("app.agents.tools.integrations.slack_tool.execute_tool", fake_execute),
        ):
            result = tool.invoke_trusted(user_id=USER, request_kwargs={})

        assert set(result) == {"messages", "mentions", "unread_count"}
        assert [m["ts"] for m in result["messages"]] == ["1"]
        assert [m["ts"] for m in result["mentions"]] == ["2"]
        assert result["unread_count"] == 2

    def test_a_workspace_with_only_mentions_does_not_report_nothing_waiting(self, tools):
        """The two lists are disjoint by construction, so a mentions-only day must not show unread_count: 0."""
        tool = tools["SLACK_CUSTOM_GATHER_CONTEXT"]
        mentions = [{"ts": str(i), "text": f"@you please look at this {i}"} for i in range(5)]

        def fake_execute(name: str, params: dict[str, Any], user_id: str, *a: Any, **k: Any):
            return {"messages": {"matches": list(mentions)}}

        with (
            stub_auth(tool),
            patch("app.agents.tools.integrations.slack_tool.execute_tool", fake_execute),
        ):
            result = tool.invoke_trusted(user_id=USER, request_kwargs={})

        assert result["messages"] == []
        assert len(result["mentions"]) == 5
        assert result["unread_count"] == 5

    def test_a_mention_outside_the_message_page_is_still_counted(self, tools):
        """The two searches use different page sizes (20 and 10), so a mention can arrive that the message search never returned."""
        tool = tools["SLACK_CUSTOM_GATHER_CONTEXT"]

        def fake_execute(name: str, params: dict[str, Any], user_id: str, *a: Any, **k: Any):
            if "@me" in params["query"]:
                return {"messages": {"matches": [{"ts": "99", "text": "@you, urgent"}]}}
            return {"messages": {"matches": [{"ts": "1", "text": "deploy is green"}]}}

        with (
            stub_auth(tool),
            patch("app.agents.tools.integrations.slack_tool.execute_tool", fake_execute),
        ):
            result = tool.invoke_trusted(user_id=USER, request_kwargs={})

        assert result["unread_count"] == 2

    def test_the_workspace_search_is_scoped_to_today(self, tools):
        tool = tools["SLACK_CUSTOM_GATHER_CONTEXT"]
        queries: list[str] = []

        def fake_execute(name: str, params: dict[str, Any], user_id: str, *a: Any, **k: Any):
            queries.append(params["query"])
            return {"messages": {"matches": []}}

        with (
            stub_auth(tool),
            patch("app.agents.tools.integrations.slack_tool.execute_tool", fake_execute),
        ):
            tool.invoke_trusted(user_id=USER, request_kwargs={})

        today = datetime.now(UTC).strftime("%Y-%m-%d")
        assert queries == [f"on:{today}", f"on:{today} @me"]

    def test_a_failing_mention_search_still_returns_the_messages(self, tools):
        tool = tools["SLACK_CUSTOM_GATHER_CONTEXT"]

        def fake_execute(name: str, params: dict[str, Any], user_id: str, *a: Any, **k: Any):
            if "@me" in params["query"]:
                raise RuntimeError("slack ratelimited")
            return {"messages": {"matches": [{"ts": "1", "text": "deploy is green"}]}}

        with (
            stub_auth(tool),
            patch("app.agents.tools.integrations.slack_tool.execute_tool", fake_execute),
        ):
            result = tool.invoke_trusted(user_id=USER, request_kwargs={})

        assert [m["ts"] for m in result["messages"]] == ["1"]
        assert result["mentions"] == []
