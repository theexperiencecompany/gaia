"""Every path a caller reaches a tool through refuses a write to a read-only grant.

The static half enumerates every dispatch_tool call in app/ and requires each to name the
PATHS entry that proves it, or why it can never hold a READ_ONLY space; the table and the
path list are tied by set equality, so a new caller (the MCP route) fails here until it
adds one row and one path. The runtime half drives each real path with a probe tool that
declares its effect in real MCP metadata, resolved through the one seam every path shares.
"""

from __future__ import annotations

import ast
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
import pytest

from app.agents.tools.execute.execute_tool import execute
from app.api.v1.endpoints.sandbox_execute import SandboxExecuteRequest, sandbox_execute
from app.config.settings import settings
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.hil import HIL_STATUS_KWARG
from app.models.execute_models import AllowedEffect, DispatchErrorKind, ToolEffect
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.services.sandbox.execute_client import mint_execute_env
from tests.factories import make_tool_call
from tests.unit.services.hil.conftest import make_request, run_through_gate

APP = Path(__file__).resolve().parents[4] / "app"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
STREAM_ID = "stream-effect"
DISPATCH = "app.agents.tools.execute.dispatch"
RESOLVER = "app.agents.tools.execute.resolver"


# --- static: every dispatch_tool caller names the path that proves it --------------------


@dataclass(frozen=True)
class DispatchCaller:
    #: The PATHS entry that proves a READ_ONLY caller here is refused a write; None only
    #: for a caller that can never hold a READ_ONLY space, with why in effect_from.
    path: str | None
    #: Where this caller's AllowedEffect comes from.
    effect_from: str


#: Every dispatch_tool call in app/, as (file, enclosing function).
DISPATCH_CALLERS: dict[tuple[str, str], DispatchCaller] = {
    ("agents/tools/execute/execute_tool.py", "execute"): DispatchCaller(
        "execute", "the run: run_effect(configurable)"
    ),
    ("api/v1/endpoints/sandbox_execute.py", "sandbox_execute"): DispatchCaller(
        "sandbox", "the token's signed effect claim"
    ),
    ("services/hil/ledger_decide.py", "_dispatch_and_finish"): DispatchCaller(
        None,
        "READ_WRITE: it redeems a write the user approved, and a READ_ONLY space refuses "
        "the approve ticket before the ledger is read",
    ),
}


def _calls_in_functions(
    node: ast.AST, function: str = "<module>"
) -> Iterator[tuple[str, ast.Call]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            yield from _calls_in_functions(child, child.name)
            continue
        if isinstance(child, ast.Call):
            yield function, child
        yield from _calls_in_functions(child, function)


def _callee(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _dispatch_sites() -> dict[tuple[str, str], bool]:
    """Every dispatch_tool call in app/ as (file, enclosing function): whether it passes space=."""
    sites: dict[tuple[str, str], bool] = {}
    for path in sorted(APP.rglob("*.py")):
        for function, call in _calls_in_functions(ast.parse(path.read_text())):
            if _callee(call) == "dispatch_tool":
                sites[(str(path.relative_to(APP)), function)] = any(
                    keyword.arg == "space" for keyword in call.keywords
                )
    return sites


def test_every_dispatch_call_site_is_classified_and_states_its_space() -> None:
    sites = _dispatch_sites()

    assert sorted(set(sites) - set(DISPATCH_CALLERS)) == [], (
        "Name the new dispatch_tool caller in DISPATCH_CALLERS with the PATHS entry that "
        "proves a READ_ONLY caller there is refused a write"
    )
    assert [site for site, states_space in sites.items() if not states_space] == []


def test_the_dispatch_caller_table_has_no_stale_entries() -> None:
    assert set(DISPATCH_CALLERS) <= set(_dispatch_sites())


def test_every_read_only_capable_caller_has_a_contract_path() -> None:
    proven = {caller.path for caller in DISPATCH_CALLERS.values() if caller.path}

    assert proven | {"gate", "gate+execute"} == set(PATHS)


# --- runtime: each path refuses a write to a read-only grant and runs the rest ------------


@dataclass(frozen=True)
class Outcome:
    #: The probe's body executed.
    ran: bool
    #: The caller answered with the read_only refusal.
    refused_read_only: bool


@dataclass
class Probe:
    """An MCP-style integration tool declaring its effect in real metadata; calls records each run."""

    tool: BaseTool
    calls: list[str] = field(default_factory=list)


def probe(effect: ToolEffect) -> Probe:
    calls: list[str] = []

    async def body(query: str) -> str:
        calls.append(query)
        return f"answered {query}"

    hint = {"readOnlyHint": True} if effect is ToolEffect.READ else {"destructiveHint": True}
    tool = StructuredTool.from_function(
        coroutine=body,
        name=f"probe_{effect.value}",
        description="Probe the effect check.",
        metadata={MCP_ANNOTATIONS_METADATA_KEY: hint},
    )
    return Probe(tool, calls)


@pytest.fixture(autouse=True)
def _sandbox_token_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 32)
    monkeypatch.setattr(
        settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/sandbox/execute"
    )


@contextmanager
def _seams(probe: Probe) -> Iterator[None]:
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
    ):
        yield


def _configurable(allowed: AllowedEffect) -> dict[str, Any]:
    return {
        "stream_id": STREAM_ID,
        "user_id": USER_ID,
        "conversation_id": "conv-effect",
        "read_only": allowed is AllowedEffect.READ_ONLY,
    }


def _execute_call(probe: Probe) -> dict[str, Any]:
    return make_tool_call(
        EXECUTE_TOOL_NAME,
        {"task_description": "probing", "tool_name": probe.tool.name, "data": {"query": "q"}},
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
        reply = await execute.ainvoke(
            _execute_call(probe), config={"configurable": _configurable(allowed)}
        )
    return Outcome(ran=bool(probe.calls), refused_read_only=_execute_refused(reply))


async def _via_sandbox(probe: Probe, allowed: AllowedEffect) -> Outcome:
    token = mint_execute_env(
        user_id=USER_ID,
        run_id="bash-effect",
        config={"configurable": _configurable(allowed)},
        sandbox_id=None,
        command_timeout_seconds=60,
        scoped_tool_names=None,
    )["GAIA_EXECUTE_TOKEN"]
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
    """Drive the bug's composition: a read-only run's execute call through the gate into the proxy."""
    configurable = _configurable(allowed)
    call = _execute_call(probe)
    request = make_request(
        name=EXECUTE_TOOL_NAME,
        args=call["args"],
        call_id=call["id"],
        tool=execute,
        configurable=configurable,
    )

    async def handler(req: ToolCallRequest) -> object:
        del req
        return await execute.ainvoke(call, config={"configurable": configurable})

    with _seams(probe):
        result = await run_through_gate(request, handler)
    return Outcome(
        ran=bool(probe.calls),
        refused_read_only=_gate_refused(result) or _execute_refused(result),
    )


#: Every way a READ_ONLY caller reaches a tool today. MCP adds one entry.
PATHS: dict[str, Callable[[Probe, AllowedEffect], Awaitable[Outcome]]] = {
    "execute": _via_execute,
    "sandbox": _via_sandbox,
    "gate": _via_gate,
    "gate+execute": _via_gate_then_execute,
}


@pytest.mark.usefixtures("fake_redis")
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


@pytest.mark.usefixtures("fake_redis")
async def test_a_read_only_caller_cannot_redeem_an_approval() -> None:
    """Approve redeems a stored write, so a READ_ONLY space refuses it before the ledger is read."""
    call = make_tool_call(
        EXECUTE_TOOL_NAME,
        {"task_description": "redeeming", "tool_name": "approve", "data": {"id": "ap_1"}},
    )
    with (
        patch("app.services.hil.ledger_decide.redeem_approved", AsyncMock()) as redeem,
        patch(f"{DISPATCH}.capture"),
    ):
        reply = await execute.ainvoke(
            call, config={"configurable": _configurable(AllowedEffect.READ_ONLY)}
        )

    assert _execute_refused(reply)
    redeem.assert_not_awaited()
