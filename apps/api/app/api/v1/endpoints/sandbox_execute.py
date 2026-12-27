"""The sandbox-facing execute route — code mode's only door back into GAIA.

Authenticated by the run's HMAC token alone (the sandbox has no session), so
the path is excluded from WorkOS auth. Credentials never leave the host: the
route resolves the user's tools and runs them server-side via the same
dispatch core the LLM-facing execute tool uses.

An agent run's scripting enforces the user's HIL approval policy (refusing
approval-requiring calls so they route through conversation execute() and
approval cards), plus layered blast-radius bounds HERE: a hard per-token call
budget, a per-minute rate limit, and an audit entry per call. A runaway or
injected script hits a wall, and every call is attributable to the exact bash
run (and sandbox) whose token made it. A connected app's run_code token names
only the app's grant, read live on every call, so its script calls in the app's
space as the grant stands then: a revoke or a narrowing lands on the next call,
and exposure, approval in GAIA and idempotency keys apply as on /mcp execute.
"""

from contextlib import nullcontext
from typing import Annotated, Any

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from app.agents.tools.execute.dispatch import (
    ToolSpace,
    dispatch_config_for,
    dispatch_tool,
)
from app.agents.tools.execute.exposure import exposed_tool_contract
from app.agents.tools.execute.tool_info import ToolContract, full_tool_info
from app.api.v1.middleware.auth import CONNECTED_APP_CONTEXT
from app.constants.execute import (
    SANDBOX_EXECUTE_BUDGET_WINDOW_SECONDS,
    SANDBOX_EXECUTE_MAX_CALLS_PER_MINUTE,
    SANDBOX_EXECUTE_MAX_CALLS_PER_TOKEN,
)
from app.models.connected_app_models import ConnectedAppAccess
from app.models.execute_models import DispatchError, DispatchErrorKind, Exposure
from app.models.field_types import WireJson
from app.services.connected_apps.clients import connected_app
from app.services.connected_apps.grants import get_active_grant
from app.services.sandbox.execute_token import SandboxExecuteClaims, claims_from_authorization
from app.services.sandbox.token_budget import TokenBudget, enforce_token_budget
from app.utils.errors import AppError
from shared.py.analytics.catalog.properties import Identifier
from shared.py.analytics.context import analytics_context
from shared.py.wide_events import log

router = APIRouter(prefix="/sandbox", tags=["Sandbox"])


class SandboxExecuteRequest(BaseModel):
    tool_name: Identifier
    data: dict[str, Any] = Field(default_factory=dict)
    #: A connected app's name for the call: a retry under it returns the first run's result.
    idempotency_key: Identifier | None = None


class SandboxExecuteResponse(BaseModel):
    ok: bool
    resolved_name: str
    output: WireJson = None
    error: DispatchError | None = None


EXECUTE_BUDGET = TokenBudget(
    key_prefix="sandbox_execute",
    max_calls=SANDBOX_EXECUTE_MAX_CALLS_PER_TOKEN,
    max_per_minute=SANDBOX_EXECUTE_MAX_CALLS_PER_MINUTE,
    window_seconds=SANDBOX_EXECUTE_BUDGET_WINDOW_SECONDS,
    exhausted_message="Sandbox execute call budget exhausted for this run",
    exhausted_fix="Batch work inside the script; a fresh bash run mints a fresh budget",
    rate_message="Sandbox execute rate limit hit",
    rate_fix="Slow the loop down or batch the work",
)


def _audit(claims: SandboxExecuteClaims, tool_name: str, ok: bool) -> None:
    # Every proxied call from sandbox code is a sensitive act on the user's
    # accounts with no per-action approval — the audit trail is the record.
    log.audit(
        "sandbox_execute call",
        actor=claims.user_id,
        tool=tool_name,
        run_id=claims.run_id,
        sandbox_id=claims.sandbox_id,
        ok=ok,
    )


_APP_DISCONNECTED = DispatchError(
    kind=DispatchErrorKind.APP_DISCONNECTED,
    detail="The user disconnected this app from GAIA, or its access lapsed, while the script ran.",
    hint="Nothing ran. Stop the script; the user can reconnect the app in GAIA to continue.",
)


async def _tool_space(claims: SandboxExecuteClaims) -> ToolSpace | DispatchError:
    """Return the space a script calls in: its app's live grant, or the minting agent's integration tools."""
    tool_names = None if claims.scoped_tool_names is None else set(claims.scoped_tool_names)
    if claims.app is not None:
        grant = await get_active_grant(claims.app.grant_id)
        if grant is None:
            return _APP_DISCONNECTED
        # Exposure decides an app's reach, internal tools included, as on its own execute.
        return ToolSpace(
            effect=ConnectedAppAccess.of(grant.scopes).effect,
            exposure=Exposure.EXTERNAL,
            app=await connected_app(grant.id, grant.client_id),
            tool_names=tool_names,
        )
    if claims.effect is None:
        raise RuntimeError(  # pragma: no mutate
            "a sandbox token with neither an app nor an effect passed validation"  # pragma: no mutate
        )
    # Integration tools only (internal ones need graph runtime), within the minting
    # agent's tool space, and gated by the user's HIL policy so approval-requiring
    # writes can never bypass GAIA's approval gate via a sandbox script.
    return ToolSpace(
        effect=claims.effect,
        exposure=Exposure.INTERNAL,
        integration_only=True,
        tool_names=tool_names,
        enforce_hil_policy=True,
    )


@router.post("/execute")
async def sandbox_execute(
    payload: SandboxExecuteRequest,
    authorization: Annotated[str, Header()] = "",  # pragma: no mutate — no scheme, same 401
) -> SandboxExecuteResponse:
    log.set(sandbox_execute={"tool_name": payload.tool_name})
    claims = claims_from_authorization(authorization, SandboxExecuteClaims)
    log.set(user={"id": claims.user_id}, sandbox_execute={"run_id": claims.run_id})
    if payload.idempotency_key is not None and claims.app is None:
        raise AppError(
            message="Idempotency keys are for a connected app's scripts",
            why="an agent run's script call has no app whose keys could scope it",
            fix="Call execute without idempotency_key",
            status_code=422,
        )
    await enforce_token_budget(EXECUTE_BUDGET, claims.run_id)
    space = await _tool_space(claims)
    if isinstance(space, DispatchError):
        _audit(claims, payload.tool_name, ok=False)
        log.set_ns("sandbox_execute", resolved_name=payload.tool_name, ok=False)
        return SandboxExecuteResponse(ok=False, resolved_name=payload.tool_name, error=space)

    # An app's script is its model acting over MCP, not GAIA's worker; the middleware
    # attributed the callback before the token said whose it is.
    with analytics_context(CONNECTED_APP_CONTEXT) if claims.app is not None else nullcontext():
        result = await dispatch_tool(
            user_id=claims.user_id,
            tool_name=payload.tool_name,
            data=payload.data,
            # Synthesized run config: the wrappers resolve per-user auth server-side
            # from this identity (Composio connected account, MCP token store).
            config=await dispatch_config_for(
                claims.user_id,
                stream_id=claims.stream_id,
                workflow_id=claims.workflow_id,
                subagent_id=claims.subagent_id,
                idempotency_key=payload.idempotency_key,
            ),
            space=space,
        )
    _audit(claims, result.resolved_name, result.ok)
    log.set_ns("sandbox_execute", resolved_name=result.resolved_name, ok=result.ok)
    return SandboxExecuteResponse(
        ok=result.ok,
        resolved_name=result.resolved_name,
        output=result.output,
        error=result.error,
    )


class SandboxToolSchemaRequest(BaseModel):
    tool_name: str = Field(min_length=1)


async def _app_tool_contract(user_id: str, tool_name: str) -> ToolContract | None:
    """Return the contract of a tool exposed to an outside app; None when no tool has the name."""
    contract = await exposed_tool_contract(user_id, tool_name)
    if not isinstance(contract, DispatchError):
        return contract
    if contract.kind is DispatchErrorKind.UNKNOWN_TOOL:
        return None
    raise AppError(
        message=contract.detail, why=str(contract.kind), fix=contract.hint, status_code=403
    )


@router.post("/tool-schema")
async def sandbox_tool_schema(
    payload: SandboxToolSchemaRequest,
    authorization: Annotated[str, Header()] = "",  # pragma: no mutate — no scheme, same 401
) -> ToolContract:
    """The full tool contract behind the discovery doc's pointer.

    Metadata only (no tool runs), but it shares the execute budget so a leaked
    token cannot use it as an unmetered probe of the catalog.
    """
    log.set(sandbox_tool_schema={"tool_name": payload.tool_name})
    claims = claims_from_authorization(authorization, SandboxExecuteClaims)
    log.set(user={"id": claims.user_id}, sandbox_tool_schema={"run_id": claims.run_id})
    await enforce_token_budget(EXECUTE_BUDGET, claims.run_id)

    if claims.app is None:
        info = await full_tool_info(claims.user_id, payload.tool_name)
    elif await get_active_grant(claims.app.grant_id) is None:
        raise AppError(
            message=_APP_DISCONNECTED.detail,
            why=str(_APP_DISCONNECTED.kind),
            fix=_APP_DISCONNECTED.hint,
            status_code=403,
        )
    else:
        info = await _app_tool_contract(claims.user_id, payload.tool_name)
    if info is None:
        raise AppError(
            message=f"Unknown tool '{payload.tool_name}'",
            why="the name resolved to no registry, MCP, or catalog tool",
            fix="Use the exact tool name from retrieve_tools or the execute schema docs",
            status_code=404,
        )
    log.set_ns("sandbox_tool_schema", resolved_name=info.tool_name)
    return info
