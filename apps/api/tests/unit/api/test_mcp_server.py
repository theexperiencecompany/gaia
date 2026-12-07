"""The /mcp tools, driven by the real MCP client through the real FastMCP app, for one injected app."""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from e2b import TimeoutException
import httpx
from mcp.types import CallToolResult, TextContent
import pytest

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.agents.tools.execute.tool_info import ToolContract
from app.api import mcp_server
from app.api.mcp_server import running_mcp_sessions
from app.config.settings import settings
from app.constants.sandbox import BASH_DEFAULT_TIMEOUT_SECONDS
from app.models.connected_app import ConnectedAppScope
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
from app.services.sandbox.execute_token import verify_execute_token
from tests.connected_app_mcp import MCP_TEST_ORIGIN, mcp_client_session, mcp_test_app

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
GRANT_ID = "grant-1"
CONFIG = {"configurable": {"user_id": USER_ID}}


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
        patch.object(mcp_server, "get_client", AsyncMock(return_value=client)),
        patch.object(mcp_server, "client_identity", MagicMock(return_value=MagicMock())) as named,
    ):
        named.return_value.name = "Claude"
        yield {"search": search, "contract": contract, "dispatch": dispatch, "config": config}


def _text(result: CallToolResult) -> str:
    [block] = result.content
    assert isinstance(block, TextContent)
    return block.text


async def test_an_app_lists_exactly_the_code_mode_and_ask_tools(seams: dict[str, Any]) -> None:
    async with mcp_client_session(READ_GRANT) as session:
        listed = await session.list_tools()

    by_name = {tool.name: tool for tool in listed.tools}
    assert sorted(by_name) == [
        "ask_gaia",
        "ask_gaia_status",
        "execute",
        "get_tool_schema",
        "run_code",
        "search_tools",
    ]
    assert by_name["search_tools"].annotations.readOnlyHint is True
    assert by_name["execute"].annotations is None
    assert by_name["execute"].inputSchema["required"] == ["tool_name", "data"]
    assert by_name["run_code"].annotations is None
    assert by_name["run_code"].inputSchema["required"] == ["script"]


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
    assert not result.isError
    assert _text(result) == '{"todos": []}'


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
    app = mcp_test_app(READ_GRANT)
    async with (
        running_mcp_sessions(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://evil.test"
        ) as http,
    ):
        response = await http.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )

    assert response.status_code == 421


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


SCRIPT_RUN = "app.services.sandbox.script_run"


@pytest.fixture
def code_mode(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Arm code mode for the user and return the flag read, so a test can turn it off."""
    monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 48)
    monkeypatch.setattr(
        settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/sandbox/execute"
    )
    flag = AsyncMock(return_value=True)
    monkeypatch.setattr(f"{SCRIPT_RUN}.is_code_mode_enabled", flag)
    return flag


@pytest.fixture
def sandbox() -> Iterator[SimpleNamespace]:
    """Stand in for the user's E2B sandbox; acquired records each acquisition."""
    sbx = SimpleNamespace(
        sandbox_id="sbx-1",
        commands=SimpleNamespace(
            run=AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="done", stderr=""))
        ),
        files=AsyncMock(),
        acquired=[],
    )

    @asynccontextmanager
    async def acquire(user_id: str) -> AsyncIterator[SimpleNamespace]:
        sbx.acquired.append(user_id)
        yield sbx

    with patch(f"{SCRIPT_RUN}.acquire_sandbox", acquire):
        yield sbx


@pytest.mark.usefixtures("seams", "code_mode")
async def test_run_code_runs_the_script_in_the_users_sandbox_with_a_write_token(
    sandbox: SimpleNamespace,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "python job.py"})

    assert sandbox.acquired == [USER_ID]
    run = sandbox.commands.run.await_args
    assert run.args == ("python job.py",)
    claims = verify_execute_token(run.kwargs["envs"]["GAIA_EXECUTE_TOKEN"])
    assert claims.user_id == USER_ID
    assert claims.effect is AllowedEffect.READ_WRITE
    assert claims.app == ConnectedApp(grant_id=GRANT_ID, name="Claude")
    assert not result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["exit_code"] == 0
    assert result.structuredContent["stdout"] == "done"
    assert result.structuredContent["log_path"].endswith(f"/{claims.run_id}.log")


@pytest.mark.usefixtures("seams", "code_mode")
async def test_each_run_code_call_gets_its_own_run_and_so_its_own_call_budget(
    sandbox: SimpleNamespace,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        await session.call_tool("run_code", {"script": "python a.py"})
        await session.call_tool("run_code", {"script": "python b.py"})

    run_ids = {
        verify_execute_token(call.kwargs["envs"]["GAIA_EXECUTE_TOKEN"]).run_id
        for call in sandbox.commands.run.await_args_list
    }
    assert len(run_ids) == 2


@pytest.mark.usefixtures("seams", "code_mode")
async def test_a_read_grant_cannot_run_code_and_is_told_it_needs_write_access(
    sandbox: SimpleNamespace,
) -> None:
    async with mcp_client_session(READ_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "python job.py"})

    assert sandbox.acquired == []
    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "read_only"
    assert "write access" in _text(result)


@pytest.mark.usefixtures("seams", "code_mode")
async def test_a_script_that_exits_non_zero_is_a_result_not_a_tool_error(
    sandbox: SimpleNamespace,
) -> None:
    sandbox.commands.run.return_value = SimpleNamespace(exit_code=2, stdout="", stderr="boom")

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "python job.py"})

    assert not result.isError
    assert result.structuredContent is not None
    assert (result.structuredContent["exit_code"], result.structuredContent["stderr"]) == (
        2,
        "boom",
    )


@pytest.mark.usefixtures("seams", "code_mode")
async def test_a_script_past_its_deadline_is_a_timeout_the_model_checks_before_retrying(
    sandbox: SimpleNamespace,
) -> None:
    sandbox.commands.run.side_effect = TimeoutException("deadline")

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "sleep 999"})

    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "timeout"
    assert f"{BASH_DEFAULT_TIMEOUT_SECONDS}s" in _text(result)
    assert "check before you retry" in _text(result)


@pytest.mark.usefixtures("seams", "code_mode")
async def test_a_blank_script_is_invalid_arguments_and_starts_no_sandbox(
    sandbox: SimpleNamespace,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "   "})

    assert sandbox.acquired == []
    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "invalid_args"
    assert "Send a non-empty script" in _text(result)


@pytest.mark.usefixtures("seams")
async def test_run_code_with_code_mode_off_names_the_fix_and_points_at_execute(
    sandbox: SimpleNamespace, code_mode: AsyncMock
) -> None:
    code_mode.return_value = False

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "python job.py"})

    assert sandbox.acquired == []
    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "code_mode_off"
    assert "CODE_MODE feature flag" in _text(result)
    assert "run each tool with execute" in _text(result)
