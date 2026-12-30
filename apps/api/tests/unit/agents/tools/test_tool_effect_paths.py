"""Every path a caller reaches a tool through refuses a write to a read-only grant.

The static half enumerates every dispatch_tool call in app/ and requires each to name the
PATHS entry that proves it, or why it can never hold a READ_ONLY space; the table and the
path list are tied by set equality, so a new caller fails here until it adds one row and
one path. The runtime half drives each real path with a probe tool that
declares its effect in real MCP metadata, resolved through the one seam every path shares.
MCP run_code reaches tools only through the sandbox route, so its tests drive a script that
calls that route with the token run_code minted, and hold it to the app's exposure, approvals
and idempotency keys as execute is.
"""

from __future__ import annotations

import ast
from collections.abc import Awaitable, Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_core.messages.tool import ToolCall, tool_call
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from mcp.types import CallToolResult
import pytest

from app.agents.tools.core.registry import ToolRegistry
from app.agents.tools.execute.batch_read_tool import BATCH_READ_TOOL_NAME, build_batch_read_tool
from app.agents.tools.execute.execute_tool import build_execute_tool, execute
from app.agents.tools.execute.read_script_tool import (
    READ_SCRIPT_TOOL_NAME,
    build_read_script_tool,
    close_read_script_pool,
)
from app.api.v1.endpoints.sandbox_execute import (
    SandboxExecuteRequest,
    SandboxExecuteResponse,
    sandbox_execute,
)
from app.config.settings import settings
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.hil import HIL_STATUS_KWARG
from app.models.agent_config import AgentConfigurable
from app.models.connected_app_models import ConnectedAppScope
from app.models.execute_models import (
    AllowedEffect,
    ApprovalLink,
    ConnectedApp,
    DispatchError,
    DispatchErrorKind,
    ToolEffect,
)
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.services.hil.connected_app import AppPending
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.services.sandbox.execute_client import (
    WORKSPACE_LAYOUT,
    agent_run_grant,
    mint_execute_env,
)
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.context import (
    AnalyticsContext,
    analytics_context,
    bound_analytics_context,
    worker_context,
)
from tests.connected_app_mcp import mcp_client_session, sandbox_scripting
from tests.factories import make_tool_call
from tests.helpers import last_await
from tests.unit.services.hil.conftest import make_request, run_through_gate

APP = Path(__file__).resolve().parents[4] / "app"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
STREAM_ID = "stream-effect"
EXECUTE_CALL_ID = "call-effect"
DISPATCH = "app.agents.tools.execute.dispatch"
RESOLVER = "app.agents.tools.execute.resolver"
MUTANT_COPY = re.compile(r"__mutmut_\d+$")


# --- static: every dispatch_tool caller names the path that proves it --------------------


@dataclass(frozen=True)
class DispatchCaller:
    #: The PATHS entry that proves a READ_ONLY caller here is refused a write; None only
    #: for a caller that can never hold a READ_ONLY space, with why in effect_from.
    path: str | None
    #: Where this caller's AllowedEffect comes from.
    effect_from: str


#: Every file in app/ that calls dispatch_tool, keyed by file alone: mutmut renames the
#: enclosing function in every copy it makes.
DISPATCH_CALLERS: dict[str, DispatchCaller] = {
    "agents/tools/execute/batch_read_tool.py": DispatchCaller(
        "batch_read", "forced READ_ONLY by build_tool_space(..., force_read_only=True)"
    ),
    "agents/tools/execute/execute_tool.py": DispatchCaller(
        "execute", "the run: run_effect(configurable)"
    ),
    "agents/tools/execute/read_script_tool.py": DispatchCaller(
        "run_read_script", "forced READ_ONLY by build_tool_space(..., force_read_only=True)"
    ),
    "api/v1/endpoints/sandbox_execute.py": DispatchCaller(
        "sandbox",
        "an agent run's signed effect claim; an app's live grant scopes: ConnectedAppAccess.effect",
    ),
    "api/mcp_server.py": DispatchCaller("mcp", "the grant's scopes: ConnectedAppAccess.effect"),
    "services/hil/ledger_decide.py": DispatchCaller(
        None,
        "READ_WRITE: it redeems a write the user approved, and a READ_ONLY space refuses "
        "the approve ticket before the ledger is read",
    ),
}


def _callee(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _live_nodes(node: ast.AST) -> Iterator[ast.AST]:
    """Walk the tree past mutmut's inactive copies (f__mutmut_3); the live f__mutmut_orig stays."""
    yield node
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) and MUTANT_COPY.search(
            child.name
        ):
            continue
        yield from _live_nodes(child)


def _dispatch_calls() -> dict[str, list[ast.Call]]:
    """Every dispatch_tool call in app/, by file relative to app/."""
    calls: dict[str, list[ast.Call]] = {}
    for path in sorted(APP.rglob("*.py")):
        for node in _live_nodes(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and _callee(node) == "dispatch_tool":
                calls.setdefault(str(path.relative_to(APP)), []).append(node)
    return calls


def test_every_dispatch_call_site_is_classified_and_states_its_space() -> None:
    calls = _dispatch_calls()

    assert sorted(set(calls) - set(DISPATCH_CALLERS)) == [], (
        "Name the new dispatch_tool caller in DISPATCH_CALLERS with the PATHS entry that "
        "proves a READ_ONLY caller there is refused a write"
    )
    assert [
        (file, call.lineno)
        for file, file_calls in calls.items()
        for call in file_calls
        if not any(keyword.arg == "space" for keyword in call.keywords)
    ] == []


def test_the_dispatch_caller_table_has_no_stale_entries() -> None:
    assert set(DISPATCH_CALLERS) <= set(_dispatch_calls())


def test_every_read_only_capable_caller_has_a_contract_path() -> None:
    proven = {caller.path for caller in DISPATCH_CALLERS.values() if caller.path}

    assert proven | {"gate", "gate+execute"} == set(PATHS) | set(ALWAYS_READ_ONLY_PATHS)
    assert not (set(PATHS) & set(ALWAYS_READ_ONLY_PATHS))


# --- runtime: each path refuses a write to a read-only grant and runs the rest ------------


@dataclass(frozen=True)
class Outcome:
    ran: bool
    refused_read_only: bool


@dataclass
class Probe:
    """An MCP-style integration tool declaring its effect in real metadata; calls records each run."""

    tool: BaseTool
    calls: list[str] = field(default_factory=list)
    #: The analytics context each run was attributed to; None outside every entry point.
    contexts: list[AnalyticsContext | None] = field(default_factory=list)


def probe(effect: ToolEffect) -> Probe:
    calls: list[str] = []
    contexts: list[AnalyticsContext | None] = []

    async def body(query: str) -> str:
        calls.append(query)
        contexts.append(bound_analytics_context())
        return f"answered {query}"

    hint = {"readOnlyHint": True} if effect is ToolEffect.READ else {"destructiveHint": True}
    tool = StructuredTool.from_function(
        coroutine=body,
        name=f"probe_{effect.value}",
        description="Probe the effect check.",
        metadata={MCP_ANNOTATIONS_METADATA_KEY: hint},
    )
    return Probe(tool, calls, contexts)


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    built = ToolRegistry()
    built.setup()
    return built


@pytest.fixture(autouse=True)
def _sandbox_token_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 32)
    monkeypatch.setattr(
        settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/sandbox/execute"
    )


@contextmanager
def _seams(probe: Probe) -> Generator[None]:
    """Resolve the probe as the user's MCP tool through the real resolve_tool; stub the rest."""
    registry = MagicMock()
    registry.get_tool_meta.return_value = None
    registry.get_tool_names.return_value = []
    owner = SimpleNamespace(
        integration_id="probe-mcp",
        client=SimpleNamespace(ensure_connected=AsyncMock(return_value=[probe.tool])),
    )
    with (
        patch(f"{RESOLVER}.get_tool_registry", AsyncMock(return_value=registry)),
        patch(f"{RESOLVER}.mcp_tool_owner", AsyncMock(return_value=owner)),
        patch(f"{DISPATCH}.choose_account", AsyncMock(return_value=None)),
        patch(f"{DISPATCH}.capture"),
        patch(f"{DISPATCH}.spawn_logged_task", MagicMock()),
        patch("app.api.v1.endpoints.sandbox_execute.enforce_token_budget", AsyncMock()),
        patch("app.services.hil.gate.resolve_policy", AsyncMock(return_value="allow")),
        patch("app.services.hil.policy.call_policy", AsyncMock(return_value="allow")),
    ):
        yield


def _configurable(allowed: AllowedEffect) -> AgentConfigurable:
    return {
        "stream_id": STREAM_ID,
        "user_id": USER_ID,
        "conversation_id": "conv-effect",
        "read_only": allowed is AllowedEffect.READ_ONLY,
    }


def _run_config(configurable: AgentConfigurable) -> RunnableConfig:
    return RunnableConfig(configurable=dict(configurable))


def _execute_call(probe: Probe) -> ToolCall:
    return tool_call(
        name=EXECUTE_TOOL_NAME,
        args={"task_description": "probing", "tool_name": probe.tool.name, "data": {"query": "q"}},
        id=EXECUTE_CALL_ID,
    )


def _execute_refused(reply: object) -> bool:
    content = reply.content if isinstance(reply, ToolMessage) else reply
    if not isinstance(content, str):
        return False
    try:
        body = json.loads(content)
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("error") == DispatchErrorKind.READ_ONLY


def _gate_refused(result: object) -> bool:
    return (
        isinstance(result, ToolMessage)
        and result.additional_kwargs.get(HIL_STATUS_KWARG) == "denied"
        and "can change data" in str(result.content)
    )


async def _via_execute(probe: Probe, allowed: AllowedEffect) -> Outcome:
    with _seams(probe):
        reply = await build_execute_tool().ainvoke(
            _execute_call(probe), config=_run_config(_configurable(allowed))
        )
    return Outcome(ran=bool(probe.calls), refused_read_only=_execute_refused(reply))


async def _via_sandbox(probe: Probe, allowed: AllowedEffect) -> Outcome:
    grant = agent_run_grant(
        _run_config(_configurable(allowed)),
        user_id=USER_ID,
        run_id="bash-effect",
        scoped_tool_names=None,
    )
    token = mint_execute_env(grant, command_timeout_seconds=60, layout=WORKSPACE_LAYOUT)[
        "GAIA_EXECUTE_TOKEN"
    ]
    with _seams(probe):
        response = await sandbox_execute(
            SandboxExecuteRequest(tool_name=probe.tool.name, data={"query": "q"}),
            authorization=f"Bearer {token}",
        )
    return Outcome(
        ran=bool(probe.calls),
        refused_read_only=response.error is not None
        and response.error.kind is DispatchErrorKind.READ_ONLY,
    )


def _app_principal(allowed: AllowedEffect) -> ConnectedAppPrincipal:
    scopes = {ConnectedAppScope.READ}
    if allowed is AllowedEffect.READ_WRITE:
        scopes.add(ConnectedAppScope.WRITE)
    return ConnectedAppPrincipal(
        grant_id="grant-effect",
        user_id=USER_ID,
        client_id="client-effect",
        scopes=frozenset(scopes),
    )


@contextmanager
def _app_named(name: str) -> Generator[None]:
    app_client = MagicMock(client_metadata=MagicMock(client_name=name, redirect_uris=[]))
    with patch(
        "app.services.connected_apps.clients.get_client", AsyncMock(return_value=app_client)
    ):
        yield


async def _via_mcp(probe: Probe, allowed: AllowedEffect) -> Outcome:
    """Call the probe through an outside app's MCP execute, on a grant of the given access."""
    with (
        _seams(probe),
        _app_named("Probe app"),
        patch("app.services.hil.connected_app.call_policy", AsyncMock(return_value="allow")),
    ):
        async with mcp_client_session(_app_principal(allowed)) as session:
            result = await session.call_tool(
                "execute", {"tool_name": probe.tool.name, "data": {"query": "q"}}
            )
    return Outcome(
        ran=bool(probe.calls),
        refused_read_only=result.isError
        and (result.structuredContent or {}).get("error") == DispatchErrorKind.READ_ONLY,
    )


async def _via_gate(probe: Probe, allowed: AllowedEffect) -> Outcome:
    request = make_request(
        name=probe.tool.name,
        args={"query": "q"},
        tool=probe.tool,
        configurable=_configurable(allowed),
    )

    async def handler(req: ToolCallRequest) -> object:
        return await probe.tool.ainvoke(req.tool_call["args"])

    with _seams(probe):
        result = await run_through_gate(request, handler)
    return Outcome(ran=bool(probe.calls), refused_read_only=_gate_refused(result))


async def _via_gate_then_execute(probe: Probe, allowed: AllowedEffect) -> Outcome:
    """Drive the bug's composition: a read-only run's execute call through the gate into the proxy.

    The gate leaves a proxied call to dispatch, so the model gets execute's read_only error.
    """
    configurable = _configurable(allowed)
    call = _execute_call(probe)
    proxy = build_execute_tool()
    request = make_request(
        name=EXECUTE_TOOL_NAME,
        args=call["args"],
        call_id=EXECUTE_CALL_ID,
        tool=proxy,
        configurable=configurable,
    )

    async def handler(req: ToolCallRequest) -> object:
        del req
        return await proxy.ainvoke(call, config=_run_config(configurable))

    with _seams(probe):
        result = await run_through_gate(request, handler)
    return Outcome(ran=bool(probe.calls), refused_read_only=_execute_refused(result))


def _batch_read_refused(reply: object) -> bool:
    content = reply.content if isinstance(reply, ToolMessage) else reply
    if not isinstance(content, str):
        return False
    try:
        body = json.loads(content)
    except ValueError:
        return False
    results = body.get("results") if isinstance(body, dict) else None
    return (
        isinstance(results, list)
        and len(results) == 1
        and isinstance(results[0], dict)
        and results[0].get("error") == DispatchErrorKind.READ_ONLY
    )


def _read_script_refused(reply: object) -> bool:
    content = reply.content if isinstance(reply, ToolMessage) else reply
    if not isinstance(content, str):
        return False
    try:
        body = json.loads(content)
    except ValueError:
        return False
    return (
        isinstance(body, dict)
        and body.get("ok") is False
        and str(DispatchErrorKind.READ_ONLY) in str(body.get("detail", ""))
    )


async def _via_batch_read(probe: Probe, allowed: AllowedEffect) -> Outcome:
    call = tool_call(
        name=BATCH_READ_TOOL_NAME,
        args={"calls": [{"tool_name": probe.tool.name, "data": {"query": "q"}}]},
        id=EXECUTE_CALL_ID,
    )
    with _seams(probe):
        reply = await build_batch_read_tool().ainvoke(
            call, config=_run_config(_configurable(allowed))
        )
    return Outcome(ran=bool(probe.calls), refused_read_only=_batch_read_refused(reply))


async def _via_run_read_script(probe: Probe, allowed: AllowedEffect) -> Outcome:
    code = f'await read_tool("{probe.tool.name}", {{"query": "q"}})'
    call = tool_call(
        name=READ_SCRIPT_TOOL_NAME,
        args={"code": code},
        id=EXECUTE_CALL_ID,
    )
    with _seams(probe):
        reply = await build_read_script_tool().ainvoke(
            call, config=_run_config(_configurable(allowed))
        )
    return Outcome(ran=bool(probe.calls), refused_read_only=_read_script_refused(reply))


#: Every way a caller whose effect follows its grant reaches a tool today.
PATHS: dict[str, Callable[[Probe, AllowedEffect], Awaitable[Outcome]]] = {
    "execute": _via_execute,
    "sandbox": _via_sandbox,
    "mcp": _via_mcp,
    "gate": _via_gate,
    "gate+execute": _via_gate_then_execute,
}

#: Callers that force READ_ONLY by construction regardless of the enclosing run's grant.
ALWAYS_READ_ONLY_PATHS: dict[str, Callable[[Probe, AllowedEffect], Awaitable[Outcome]]] = {
    "batch_read": _via_batch_read,
    "run_read_script": _via_run_read_script,
}


@pytest.mark.usefixtures("fake_redis", "no_stored_home_timezone")
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    ("effect", "allowed", "expected"),
    [
        (ToolEffect.WRITE, AllowedEffect.READ_ONLY, Outcome(ran=False, refused_read_only=True)),
        (ToolEffect.READ, AllowedEffect.READ_ONLY, Outcome(ran=True, refused_read_only=False)),
        (ToolEffect.WRITE, AllowedEffect.READ_WRITE, Outcome(ran=True, refused_read_only=False)),
    ],
    ids=["write-on-read-only", "read-on-read-only", "write-on-read-write"],
)
async def test_a_caller_reaches_only_what_its_grant_allows(
    path: str, effect: ToolEffect, allowed: AllowedEffect, expected: Outcome
) -> None:
    assert await PATHS[path](probe(effect), allowed) == expected


@pytest.mark.usefixtures("fake_redis", "no_stored_home_timezone")
@pytest.mark.parametrize("path", ALWAYS_READ_ONLY_PATHS)
@pytest.mark.parametrize(
    ("effect", "allowed", "expected"),
    [
        (ToolEffect.WRITE, AllowedEffect.READ_ONLY, Outcome(ran=False, refused_read_only=True)),
        (ToolEffect.READ, AllowedEffect.READ_ONLY, Outcome(ran=True, refused_read_only=False)),
        (ToolEffect.WRITE, AllowedEffect.READ_WRITE, Outcome(ran=False, refused_read_only=True)),
        (ToolEffect.READ, AllowedEffect.READ_WRITE, Outcome(ran=True, refused_read_only=False)),
    ],
    ids=[
        "write-on-read-only",
        "read-on-read-only",
        "write-on-read-write",
        "read-on-read-write",
    ],
)
async def test_always_read_only_callers_refuse_writes_under_every_grant(
    path: str, effect: ToolEffect, allowed: AllowedEffect, expected: Outcome
) -> None:
    try:
        assert await ALWAYS_READ_ONLY_PATHS[path](probe(effect), allowed) == expected
    finally:
        await close_read_script_pool()


@pytest.mark.usefixtures("fake_redis")
async def test_a_read_only_caller_cannot_redeem_an_approval() -> None:
    call = make_tool_call(
        EXECUTE_TOOL_NAME,
        {"task_description": "redeeming", "tool_name": "approve", "data": {"id": "ap_1"}},
    )
    with (
        patch("app.services.hil.ledger_decide.redeem_approved", AsyncMock()) as redeem,
        patch(f"{DISPATCH}.capture"),
    ):
        reply = await execute.ainvoke(
            call, config=_run_config(_configurable(AllowedEffect.READ_ONLY))
        )

    assert _execute_refused(reply)
    redeem.assert_not_awaited()


@dataclass(frozen=True)
class RunCodeRun:
    result: CallToolResult
    answers: list[SandboxExecuteResponse]


async def _run_code(principal: ConnectedAppPrincipal, *calls: dict[str, object]) -> RunCodeRun:
    """Run a script through an outside app's MCP run_code whose gaia client makes calls."""
    live_grant = SimpleNamespace(
        id=principal.grant_id, client_id=principal.client_id, scopes=list(principal.scopes)
    )
    with (
        _app_named("Probe app"),
        patch(
            "app.api.v1.endpoints.sandbox_execute.get_active_grant",
            AsyncMock(return_value=live_grant),
        ),
        sandbox_scripting(*calls) as answers,
    ):
        async with mcp_client_session(principal) as session:
            result = await session.call_tool("run_code", {"script": "python probe.py"})
    return RunCodeRun(result, answers)


def _query(probe: Probe, idempotency_key: str | None = None) -> dict[str, object]:
    call: dict[str, object] = {"tool_name": probe.tool.name, "data": {"query": "q"}}
    if idempotency_key is not None:
        call["idempotency_key"] = idempotency_key
    return call


async def _via_run_code(probe: Probe, allowed: AllowedEffect) -> Outcome:
    """Run a script through an outside app's MCP run_code that calls the probe from the sandbox."""
    with (
        _seams(probe),
        patch("app.services.hil.connected_app.call_policy", AsyncMock(return_value="allow")),
    ):
        run = await _run_code(_app_principal(allowed), _query(probe))
    return Outcome(
        ran=bool(probe.calls),
        refused_read_only=run.result.isError
        and (run.result.structuredContent or {}).get("error") == DispatchErrorKind.READ_ONLY,
    )


@pytest.mark.usefixtures("fake_redis", "no_stored_home_timezone")
@pytest.mark.parametrize(
    ("effect", "allowed", "expected"),
    [
        (ToolEffect.WRITE, AllowedEffect.READ_ONLY, Outcome(ran=False, refused_read_only=True)),
        (ToolEffect.READ, AllowedEffect.READ_ONLY, Outcome(ran=False, refused_read_only=True)),
        (ToolEffect.WRITE, AllowedEffect.READ_WRITE, Outcome(ran=True, refused_read_only=False)),
    ],
    ids=["write-on-read-only", "read-on-read-only", "write-on-read-write"],
)
async def test_run_code_needs_a_write_grant_and_its_script_then_reaches_write_tools(
    effect: ToolEffect, allowed: AllowedEffect, expected: Outcome
) -> None:
    assert await _via_run_code(probe(effect), allowed) == expected


# --- run_code: a script holds to its app's exposure, approvals and idempotency ------------


WRITE_APP = _app_principal(AllowedEffect.READ_WRITE)


@pytest.mark.usefixtures("fake_redis", "no_stored_home_timezone")
async def test_a_run_code_scripts_call_waiting_on_approval_is_held_with_the_gaia_link() -> None:
    write = probe(ToolEffect.WRITE)
    link = ApprovalLink(approval_id="ap_1", url="https://gaia.test/c/connected-apps")
    pending = AppPending(
        link=link,
        error=DispatchError(
            kind=DispatchErrorKind.APPROVAL_PENDING,
            detail="Probe app asked to run 'probe_write'.",
            hint=f"Ask the user to approve it at {link.url}, then call again.",
        ),
    )
    with (
        _seams(write),
        patch(
            "app.services.hil.connected_app.app_call_verdict", AsyncMock(return_value=pending)
        ) as verdict,
    ):
        run = await _run_code(WRITE_APP, _query(write))

    assert write.calls == []
    [answer] = run.answers
    assert answer.error == pending.error
    [asked] = last_await(verdict).args
    assert asked.app == ConnectedApp(grant_id="grant-effect", name="Probe app")


@pytest.mark.usefixtures("fake_redis")
async def test_a_run_code_script_is_refused_a_tool_never_exposed_to_outside_apps(
    registry: ToolRegistry,
) -> None:
    run_tool = AsyncMock()
    with (
        patch(f"{RESOLVER}.get_tool_registry", AsyncMock(return_value=registry)),
        patch(f"{DISPATCH}.invoke_tool", run_tool),
        patch(f"{DISPATCH}.capture"),
        patch(f"{DISPATCH}.stored_home_timezone", AsyncMock(return_value=None)),
        patch("app.api.v1.endpoints.sandbox_execute.enforce_token_budget", AsyncMock()),
    ):
        run = await _run_code(
            WRITE_APP, {"tool_name": "set_approval_rule", "data": {"rule": "never_ask"}}
        )

    run_tool.assert_not_awaited()
    [answer] = run.answers
    assert answer.error is not None
    assert answer.error.kind is DispatchErrorKind.NOT_EXPOSED


@pytest.mark.usefixtures("fake_redis", "no_stored_home_timezone")
async def test_a_run_code_scripts_retry_under_the_same_idempotency_key_runs_once() -> None:
    write = probe(ToolEffect.WRITE)
    with (
        _seams(write),
        patch("app.services.hil.connected_app.call_policy", AsyncMock(return_value="allow")),
    ):
        run = await _run_code(WRITE_APP, _query(write, "k-1"), _query(write, "k-1"))

    assert write.calls == ["q"]
    first, retried = run.answers
    assert first.ok
    assert retried == first


@pytest.mark.usefixtures("fake_redis", "no_stored_home_timezone")
async def test_a_run_code_scripts_calls_are_its_apps_model_acting_over_mcp() -> None:
    read = probe(ToolEffect.READ)
    with (
        _seams(read),
        patch("app.services.hil.connected_app.call_policy", AsyncMock(return_value="allow")),
    ):
        await _run_code(WRITE_APP, _query(read))

    assert [context and context.attribution for context in read.contexts] == [
        Attribution(actor=Actor.AGENT, trigger=Trigger.INTERACTIVE, surface=EntrySurface.MCP)
    ]


@pytest.mark.usefixtures("fake_redis", "no_stored_home_timezone")
async def test_an_agent_runs_script_calls_stay_the_workers() -> None:
    read = probe(ToolEffect.READ)
    grant = agent_run_grant(
        _run_config(_configurable(AllowedEffect.READ_WRITE)),
        user_id=USER_ID,
        run_id="bash-attribution",
        scoped_tool_names=None,
    )
    token = mint_execute_env(grant, command_timeout_seconds=60, layout=WORKSPACE_LAYOUT)[
        "GAIA_EXECUTE_TOKEN"
    ]
    with _seams(read), analytics_context(worker_context(Trigger.SYSTEM)):
        await sandbox_execute(
            SandboxExecuteRequest.model_validate(_query(read)), authorization=f"Bearer {token}"
        )

    assert [context and context.attribution for context in read.contexts] == [
        Attribution(actor=Actor.AGENT, trigger=Trigger.SYSTEM, surface=EntrySurface.WORKER)
    ]
