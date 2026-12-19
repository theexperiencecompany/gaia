"""The /mcp tools, driven by the real MCP client through the real FastMCP app, for one injected app."""

from collections.abc import Iterator
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
import httpx
from mcp.types import CallToolResult, TextContent
import pytest

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.agents.tools.execute.tool_info import ToolContract
from app.api import mcp_server
from app.api.mcp_server import running_mcp_sessions
from app.constants.execute import RAN_AS_ACCOUNT_KEY
from app.models.connected_app_models import ConnectedAppScope
from app.models.execute_models import (
    AllowedEffect,
    ApprovalLink,
    ConnectedApp,
    DispatchError,
    DispatchErrorKind,
    ExposedTool,
    Exposure,
    ToolEffect,
)
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.utils.output_limiter import DEFAULT_HEAD_BYTES, DEFAULT_TAIL_BYTES
from tests.connected_app_mcp import MCP_TEST_ORIGIN, mcp_client_session, mcp_test_app

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
GRANT_ID = "grant-1"
CONFIG = {"configurable": {"user_id": USER_ID}}
TOOLS_LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
MCP_ACCEPT = {"Accept": "application/json, text/event-stream"}


def _principal(*scopes: ConnectedAppScope) -> ConnectedAppPrincipal:
    return ConnectedAppPrincipal(
        grant_id=GRANT_ID, user_id=USER_ID, client_id="client-1", scopes=frozenset(scopes)
    )


READ_GRANT = _principal(ConnectedAppScope.READ)
WRITE_GRANT = _principal(ConnectedAppScope.READ, ConnectedAppScope.WRITE)


@pytest.fixture
def seams() -> Iterator[dict[str, MagicMock]]:
    client = MagicMock()
    with (
        patch.object(mcp_server, "search_exposed_tools", AsyncMock()) as search,
        patch.object(mcp_server, "exposed_tool_contract", AsyncMock()) as contract,
        patch.object(mcp_server, "dispatch_tool", AsyncMock()) as dispatch,
        patch.object(mcp_server, "dispatch_config_for", AsyncMock(return_value=CONFIG)) as config,
        patch.object(mcp_server, "get_client", AsyncMock(return_value=client)) as get_client,
        patch.object(mcp_server, "client_identity", MagicMock(return_value=MagicMock())) as named,
    ):
        named.return_value.name = "Claude"
        yield {
            "search": search,
            "contract": contract,
            "dispatch": dispatch,
            "config": config,
            "get_client": get_client,
        }


def _text(result: CallToolResult) -> str:
    [block] = result.content
    assert isinstance(block, TextContent)
    return block.text


async def _post_tools_list(base_url: str, headers: dict[str, str]) -> httpx.Response:
    """POST one bare tools/list, with no initialize and no session id, as a fresh replica sees it."""
    app = mcp_test_app(READ_GRANT)
    async with (
        running_mcp_sessions(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base_url) as http,
    ):
        return await http.post("/mcp", json=TOOLS_LIST, headers={**MCP_ACCEPT, **headers})


def _listed_tool_names(response: httpx.Response) -> list[str]:
    [data] = [line for line in response.text.splitlines() if line.startswith("data:")]
    return sorted(
        tool["name"] for tool in json.loads(data.removeprefix("data:"))["result"]["tools"]
    )


async def test_an_app_meets_gaia_by_name_with_instructions_naming_the_three_tools(
    seams: dict[str, Any],
) -> None:
    async with mcp_client_session(READ_GRANT) as session:
        hello = await session.initialize()

    assert hello.serverInfo.name == "GAIA"
    assert hello.instructions is not None
    for tool in ("search_tools", "get_tool_schema", "execute"):
        assert tool in hello.instructions


async def test_an_app_lists_exactly_the_three_code_mode_tools(seams: dict[str, Any]) -> None:
    async with mcp_client_session(READ_GRANT) as session:
        listed = await session.list_tools()

    by_name = {tool.name: tool for tool in listed.tools}
    assert sorted(by_name) == ["execute", "get_tool_schema", "search_tools"]
    for read_tool in ("search_tools", "get_tool_schema"):
        annotations = by_name[read_tool].annotations
        assert annotations is not None
        assert annotations.readOnlyHint is True
        assert annotations.openWorldHint is False
    assert by_name["execute"].annotations is None
    assert by_name["execute"].inputSchema["required"] == ["tool_name", "data"]


async def test_search_tools_returns_the_exposed_tools_for_the_apps_user(
    seams: dict[str, Any],
) -> None:
    seams["search"].return_value = [
        ExposedTool(name="list_todos", description="List todos.", effect=ToolEffect.READ)
    ]

    async with mcp_client_session(READ_GRANT) as session:
        result = await session.call_tool("search_tools", {"query": "my todos"})

    seams["search"].assert_awaited_once_with(USER_ID, "my todos")
    assert not result.isError
    assert result.structuredContent == {
        "tools": [{"name": "list_todos", "description": "List todos.", "effect": "read"}]
    }


async def test_get_tool_schema_returns_the_contract_or_the_refusal(seams: dict[str, Any]) -> None:
    seams["contract"].side_effect = [
        ToolContract(tool_name="list_todos", description="List.", input_schema={"type": "object"}),
        DispatchError(kind=DispatchErrorKind.NOT_EXPOSED, detail="Not open.", hint="Use another."),
    ]

    async with mcp_client_session(READ_GRANT) as session:
        found = await session.call_tool("get_tool_schema", {"tool_name": "list_todos"})
        refused = await session.call_tool("get_tool_schema", {"tool_name": "set_approval_rule"})

    assert [call.args for call in seams["contract"].await_args_list] == [
        (USER_ID, "list_todos"),
        (USER_ID, "set_approval_rule"),
    ]
    assert not found.isError
    assert found.structuredContent is not None
    assert found.structuredContent["input_schema"] == {"type": "object"}
    assert refused.isError
    assert _text(refused) == "Not open. Use another."
    assert refused.structuredContent == {
        "error": "not_exposed",
        "detail": "Not open.",
        "hint": "Use another.",
    }


@pytest.mark.parametrize(
    ("principal", "effect"),
    [(READ_GRANT, AllowedEffect.READ_ONLY), (WRITE_GRANT, AllowedEffect.READ_WRITE)],
    ids=["read-grant", "write-grant"],
)
async def test_execute_dispatches_in_the_apps_external_space_with_its_grants_effect(
    seams: dict[str, Any], principal: ConnectedAppPrincipal, effect: AllowedEffect
) -> None:
    seams["dispatch"].return_value = ToolExecutionResult(
        ok=True, resolved_name="list_todos", output={"todos": []}
    )

    async with mcp_client_session(principal) as session:
        result = await session.call_tool(
            "execute",
            {"tool_name": "list_todos", "data": {"limit": 3}, "idempotency_key": "call-7"},
        )

    seams["config"].assert_awaited_once_with(USER_ID, idempotency_key="call-7")
    call = seams["dispatch"].await_args.kwargs
    assert call["user_id"] == USER_ID
    assert call["tool_name"] == "list_todos"
    assert call["data"] == {"limit": 3}
    assert call["config"] == CONFIG
    assert call["space"].effect is effect
    assert call["space"].exposure is Exposure.EXTERNAL
    assert call["space"].app == ConnectedApp(grant_id=GRANT_ID, name="Claude")
    seams["get_client"].assert_awaited_once_with("client-1")
    assert not result.isError
    assert _text(result) == '{"todos": []}'


async def test_execute_names_the_account_a_call_ran_as(seams: dict[str, Any]) -> None:
    seams["dispatch"].return_value = ToolExecutionResult(
        ok=True, resolved_name="GMAIL_FETCH_EMAILS", output={"emails": []}, account="work@acme.test"
    )

    async with mcp_client_session(READ_GRANT) as session:
        result = await session.call_tool("execute", {"tool_name": "GMAIL_FETCH_EMAILS", "data": {}})

    assert json.loads(_text(result)) == {RAN_AS_ACCOUNT_KEY: "work@acme.test", "emails": []}


async def test_an_oversized_result_reaches_the_app_capped_and_says_it_was_truncated(
    seams: dict[str, Any],
) -> None:
    head, middle, tail = "A" * DEFAULT_HEAD_BYTES, "~" * 50_000, "Z" * DEFAULT_TAIL_BYTES
    seams["dispatch"].return_value = ToolExecutionResult(
        ok=True, resolved_name="GMAIL_FETCH_EMAILS", output=head + middle + tail
    )

    async with mcp_client_session(READ_GRANT) as session:
        result = await session.call_tool("execute", {"tool_name": "GMAIL_FETCH_EMAILS", "data": {}})

    text = _text(result)
    note, _, body = text.partition("\n")
    assert not result.isError
    assert "truncated" in note
    assert "narrow" in note
    assert body.lstrip().startswith(head)
    assert body.endswith(tail)
    assert "~" not in text
    assert len(text.encode()) < DEFAULT_HEAD_BYTES + DEFAULT_TAIL_BYTES + 1000


async def test_a_result_within_the_cap_reaches_the_app_whole(seams: dict[str, Any]) -> None:
    output = "A" * (DEFAULT_HEAD_BYTES + DEFAULT_TAIL_BYTES)
    seams["dispatch"].return_value = ToolExecutionResult(
        ok=True, resolved_name="GMAIL_FETCH_EMAILS", output=output
    )

    async with mcp_client_session(READ_GRANT) as session:
        result = await session.call_tool("execute", {"tool_name": "GMAIL_FETCH_EMAILS", "data": {}})

    assert _text(result) == output


async def test_a_call_waiting_on_approval_is_a_tool_error_with_the_gaia_link(
    seams: dict[str, Any],
) -> None:
    link = ApprovalLink(approval_id="ap_1", url="https://gaia.test/c/1")
    seams["dispatch"].return_value = ToolExecutionResult(
        ok=False,
        resolved_name="GMAIL_SEND_EMAIL",
        error=DispatchError(
            kind=DispatchErrorKind.APPROVAL_PENDING,
            detail="Needs approval.",
            hint=f"Ask the user to approve it at {link.url}.",
        ),
        approval=link,
    )

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("execute", {"tool_name": "GMAIL_SEND_EMAIL", "data": {}})

    assert result.isError
    assert _text(result) == f"Needs approval. Ask the user to approve it at {link.url}."
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "approval_pending"
    assert result.structuredContent["approval"] == {"approval_id": "ap_1", "url": link.url}


async def test_a_request_for_another_host_is_refused_before_any_tool(
    seams: dict[str, Any],
) -> None:
    response = await _post_tools_list("https://evil.test", {})

    assert response.status_code == 421


async def test_a_page_on_another_origin_is_refused_and_gaias_own_origin_answered(
    seams: dict[str, Any],
) -> None:
    foreign = await _post_tools_list(MCP_TEST_ORIGIN, {"Origin": "https://evil.test"})
    own = await _post_tools_list(MCP_TEST_ORIGIN, {"Origin": MCP_TEST_ORIGIN})

    assert foreign.status_code == 403
    assert own.status_code == 200
    assert _listed_tool_names(own) == ["execute", "get_tool_schema", "search_tools"]


async def test_any_replica_answers_a_request_with_no_session(seams: dict[str, Any]) -> None:
    response = await _post_tools_list(MCP_TEST_ORIGIN, {})

    assert response.status_code == 200
    assert "mcp-session-id" not in response.headers
    assert _listed_tool_names(response) == ["execute", "get_tool_schema", "search_tools"]


async def test_the_server_answers_at_the_resource_path_the_auth_middleware_guards(
    seams: dict[str, Any],
) -> None:
    with patch.object(mcp_server, "MCP_RESOURCE_PATH", "/gaia-mcp"):
        app = mcp_test_app(READ_GRANT)
    async with (
        running_mcp_sessions(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=MCP_TEST_ORIGIN) as http,
    ):
        response = await http.post("/gaia-mcp", json=TOOLS_LIST, headers=MCP_ACCEPT)

    assert response.status_code == 200
    assert _listed_tool_names(response) == ["execute", "get_tool_schema", "search_tools"]


async def test_an_app_without_the_mcp_server_runs_its_lifespan_untouched() -> None:
    entered = False
    async with running_mcp_sessions(FastAPI()):
        entered = True

    assert entered


async def test_the_server_answers_nothing_until_the_lifespan_runs_its_sessions() -> None:
    app = mcp_test_app(READ_GRANT)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url=MCP_TEST_ORIGIN) as http:
        response = await http.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )

    assert response.status_code == 500


async def test_an_unexpected_failure_reaches_the_request_log_not_only_the_app(
    seams: dict[str, Any],
) -> None:
    seams["dispatch"].side_effect = RuntimeError("mongo is down")

    with patch.object(mcp_server, "log") as log:
        async with mcp_client_session(WRITE_GRANT) as session:
            result = await session.call_tool("execute", {"tool_name": "list_todos", "data": {}})

    assert result.isError
    log.error.assert_called_once()
    assert log.error.call_args.kwargs["tool"] == "execute"
    assert log.error.call_args.kwargs["error_type"] == "RuntimeError"


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("search_tools", {"query": "todos"}),
        ("get_tool_schema", {"tool_name": "list_todos"}),
        ("execute", {"tool_name": "list_todos", "data": {}}),
    ],
)
async def test_an_unexpected_failure_tells_the_app_nothing_of_the_exception(
    seams: dict[str, Any], tool: str, arguments: dict[str, object]
) -> None:
    internals = "mongo-internal.svc:27017 password=hunter2"
    for seam in ("search", "contract", "dispatch"):
        seams[seam].side_effect = ConnectionError(internals)

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool(tool, arguments)

    assert result.isError
    shown = _text(result)
    assert shown == "GAIA hit an internal error running this tool. Try again in a moment."
    assert "mongo-internal" not in shown
    assert "hunter2" not in shown
    assert "ConnectionError" not in shown
    assert result.structuredContent is None
