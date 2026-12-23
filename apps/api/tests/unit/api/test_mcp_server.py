"""The /mcp tools, driven by the real MCP client through the real FastMCP app, for one injected app."""

from collections.abc import Iterator
from datetime import UTC, datetime
import json
from types import MethodType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from e2b import AsyncSandbox, TimeoutException
from fastapi import FastAPI
import httpx
from mcp.types import CallToolResult, TextContent
import pytest

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.agents.tools.execute.tool_info import ToolContract
from app.api import mcp_server
from app.api.mcp_server import running_mcp_sessions
from app.api.v1.middleware.tiered_rate_limiter import (
    CostBudgetExceededException,
    TieredRateLimiter,
    tiered_limiter,
)
from app.config.rate_limits import FEATURE_LIMITS, RateLimitConfig, get_limits_for_plan
from app.config.settings import settings
from app.constants.connected_apps import CONNECTED_APP_RUN_CODE_FEATURE_KEY
from app.constants.execute import RAN_AS_ACCOUNT_KEY
from app.constants.sandbox import BASH_DEFAULT_TIMEOUT_SECONDS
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
from app.models.payment_models import PlanType
from app.services.connected_apps import clients
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.services.sandbox import lifecycle
from app.services.sandbox.execute_token import AppRun, SandboxExecuteClaims, verify_sandbox_token
from app.services.sandbox.lifecycle import SANDBOX_CREATION_FEATURE_KEY
from app.utils.output_limiter import DEFAULT_HEAD_BYTES, DEFAULT_TAIL_BYTES
from tests.connected_app_mcp import MCP_TEST_ORIGIN, mcp_client_session, mcp_test_app
from tests.helpers import last_await

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
GRANT_ID = "grant-1"
CONFIG = {"configurable": {"user_id": USER_ID}}
TOOLS_LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
MCP_ACCEPT = {"Accept": "application/json, text/event-stream"}
LIMITER = "app.api.v1.middleware.tiered_rate_limiter"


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
        patch.object(clients, "get_client", AsyncMock(return_value=client)) as get_client,
        patch.object(clients, "client_identity", MagicMock(return_value=MagicMock())) as named,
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


async def test_an_app_meets_gaia_by_name_with_instructions_naming_every_tool(
    seams: dict[str, Any],
) -> None:
    async with mcp_client_session(READ_GRANT) as session:
        hello = await session.initialize()

    assert hello.serverInfo.name == "GAIA"
    assert hello.instructions is not None
    for tool in (
        "search_tools",
        "get_tool_schema",
        "execute",
        "run_code",
        "ask_gaia",
        "ask_gaia_status",
    ):
        assert tool in hello.instructions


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
    for read_tool in ("search_tools", "get_tool_schema"):
        annotations = by_name[read_tool].annotations
        assert annotations is not None
        assert annotations.readOnlyHint is True
        assert annotations.openWorldHint is False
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
    call = last_await(seams["dispatch"]).kwargs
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
    assert _listed_tool_names(own) == [
        "ask_gaia",
        "ask_gaia_status",
        "execute",
        "get_tool_schema",
        "run_code",
        "search_tools",
    ]


async def test_any_replica_answers_a_request_with_no_session(seams: dict[str, Any]) -> None:
    response = await _post_tools_list(MCP_TEST_ORIGIN, {})

    assert response.status_code == 200
    assert "mcp-session-id" not in response.headers
    assert _listed_tool_names(response) == [
        "ask_gaia",
        "ask_gaia_status",
        "execute",
        "get_tool_schema",
        "run_code",
        "search_tools",
    ]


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
    assert _listed_tool_names(response) == [
        "ask_gaia",
        "ask_gaia_status",
        "execute",
        "get_tool_schema",
        "run_code",
        "search_tools",
    ]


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
def sandbox(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Stand in for the E2B provider under the real lifecycle; created records each new sandbox."""
    commands = SimpleNamespace(
        run=AsyncMock(return_value=SimpleNamespace(exit_code=0, stdout="done", stderr=""))
    )
    created: list[SimpleNamespace] = []

    def create(**kwargs: Any) -> SimpleNamespace:
        sbx = SimpleNamespace(
            sandbox_id=f"sbx-{len(created)}",
            user_id=kwargs["metadata"]["user_id"],
            commands=commands,
            files=AsyncMock(),
            kill=AsyncMock(return_value=True),
        )
        created.append(sbx)
        return sbx

    monkeypatch.setattr(lifecycle, "use_local_sandbox", AsyncMock(return_value=False))
    monkeypatch.setattr(lifecycle, "_resolved_e2b_api_key", AsyncMock(return_value="e2b-key"))
    monkeypatch.setattr(settings, "E2B_TEMPLATE_ID", "tmpl-default")
    monkeypatch.setattr(AsyncSandbox, "create", AsyncMock(side_effect=create))
    monkeypatch.setattr(lifecycle, "enforce_cost_budget", AsyncMock())
    return SimpleNamespace(commands=commands, created=created)


@pytest.mark.usefixtures("seams", "code_mode")
async def test_run_code_runs_the_script_in_the_users_sandbox_with_a_write_token(
    sandbox: SimpleNamespace,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "python job.py"})

    [sbx] = sandbox.created
    assert sbx.user_id == USER_ID
    sbx.kill.assert_awaited_once()
    run = sandbox.commands.run.await_args
    assert run.args == ("python job.py",)
    claims = verify_sandbox_token(run.kwargs["envs"]["GAIA_EXECUTE_TOKEN"], SandboxExecuteClaims)
    assert claims.user_id == USER_ID
    assert claims.effect is None
    assert claims.app == AppRun(grant_id=GRANT_ID)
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
        verify_sandbox_token(call.kwargs["envs"]["GAIA_EXECUTE_TOKEN"], SandboxExecuteClaims).run_id
        for call in sandbox.commands.run.await_args_list
    }
    assert len(run_ids) == 2


@pytest.mark.usefixtures("seams", "code_mode")
async def test_a_read_grant_cannot_run_code_and_is_told_it_needs_write_access(
    sandbox: SimpleNamespace,
) -> None:
    async with mcp_client_session(READ_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "python job.py"})

    assert sandbox.created == []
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
    assert result.structuredContent["detail"] == (
        f"The script was still running after {BASH_DEFAULT_TIMEOUT_SECONDS}s and was stopped."
    )
    assert result.structuredContent["hint"] == (
        "Tool calls it made before then may have run, so check before you retry. "
        "Split long work into shorter scripts."
    )


@pytest.mark.usefixtures("seams", "code_mode")
async def test_a_blank_script_is_invalid_arguments_and_starts_no_sandbox(
    sandbox: SimpleNamespace,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "   "})

    assert sandbox.created == []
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

    assert sandbox.created == []
    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "code_mode_off"
    assert "CODE_MODE feature flag" in _text(result)
    assert "run each tool with execute" in _text(result)


@pytest.fixture
def real_limiter() -> Iterator[None]:
    """Run the real tiered limiter (the suite stubs it) on fake Redis, without its upsell side effects."""
    with (
        patch.object(
            tiered_limiter,
            "check_and_increment",
            MethodType(TieredRateLimiter.check_and_increment, tiered_limiter),
        ),
        patch(f"{LIMITER}.capture_limit_hit"),
        patch(f"{LIMITER}.schedule_limit_upsell"),
    ):
        yield


@pytest.mark.usefixtures("seams", "code_mode", "fake_redis", "free_plan", "real_limiter")
async def test_run_code_past_the_users_quota_runs_nothing_and_says_so(
    sandbox: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    daily = get_limits_for_plan(CONNECTED_APP_RUN_CODE_FEATURE_KEY, PlanType.FREE).day
    roomy = RateLimitConfig(day=daily + 1)  # so the run_code quota is the limit that binds
    creation = FEATURE_LIMITS[SANDBOX_CREATION_FEATURE_KEY].model_copy(update={"free": roomy})
    monkeypatch.setitem(FEATURE_LIMITS, SANDBOX_CREATION_FEATURE_KEY, creation)

    async with mcp_client_session(WRITE_GRANT) as session:
        for _ in range(daily):
            await session.call_tool("run_code", {"script": "python job.py"})
        result = await session.call_tool("run_code", {"script": "python job.py"})

    assert len(sandbox.created) == daily
    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "limit_reached"
    assert result.structuredContent["detail"] == (
        "The user has used up the run_code scripts their GAIA plan allows for now."
    )
    until = (
        result.structuredContent["hint"]
        .removeprefix("Nothing ran. Until ")
        .removesuffix(", run each tool with execute.")
    )
    assert datetime.fromisoformat(until) > datetime.now(UTC)


@pytest.mark.usefixtures("seams", "code_mode", "fake_redis", "free_plan", "real_limiter")
async def test_each_run_code_call_spends_a_sandbox_creation_and_past_that_limit_runs_nothing(
    sandbox: SimpleNamespace,
) -> None:
    allowed = get_limits_for_plan(SANDBOX_CREATION_FEATURE_KEY, PlanType.FREE).day
    assert allowed < get_limits_for_plan(CONNECTED_APP_RUN_CODE_FEATURE_KEY, PlanType.FREE).day

    async with mcp_client_session(WRITE_GRANT) as session:
        for _ in range(allowed):
            ran = await session.call_tool("run_code", {"script": "python job.py"})
            assert not ran.isError
        result = await session.call_tool("run_code", {"script": "python job.py"})

    assert len(sandbox.created) == allowed
    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "limit_reached"
    assert "sandbox creation limit reached" in _text(result)
    assert result.structuredContent["hint"] == (
        "Nothing ran. Until the allowance resets, run each tool with execute."
    )


@pytest.mark.usefixtures("seams", "code_mode")
async def test_run_code_on_a_spent_cost_budget_creates_no_sandbox_and_says_so(
    sandbox: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    spent = CostBudgetExceededException(SANDBOX_CREATION_FEATURE_KEY)
    monkeypatch.setattr(lifecycle, "enforce_cost_budget", AsyncMock(side_effect=spent))

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("run_code", {"script": "python job.py"})

    assert sandbox.created == []
    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "limit_reached"
    assert result.structuredContent["detail"] == spent.message
    assert result.structuredContent["hint"] == (
        "Nothing ran. Until the allowance resets, run each tool with execute."
    )
