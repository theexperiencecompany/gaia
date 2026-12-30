"""The dispatch core: resolve → validate → invoke, for both execute surfaces.

The LLM-facing ``execute`` tool and the sandbox code-mode route both call
``dispatch_tool`` — there is exactly one place a proxied tool is resolved,
validated and run, so classification, analytics and error shapes cannot drift
between the two surfaces.

Predictable failures (unknown tool, out-of-scope tool, args that fail the
schema, a tool that outruns the execution bound) return a structured error the
model can act on. Other infrastructure failures propagate to the caller's error
handling (the ToolNode's error formatting, the route's 500) — they are not the
model's mistake to correct.
"""

import asyncio
from collections.abc import Container
from dataclasses import dataclass
from datetime import datetime
import re
from typing import Any, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from prometheus_client import Counter
from pydantic import BaseModel, JsonValue, ValidationError

from app.agents.tools.execute.account_choice import choose_account, tool_used, with_account
from app.agents.tools.execute.effect import effect_refusal
from app.agents.tools.execute.effect_claims import (
    EffectClaim,
    EffectInterrupted,
    EffectKeyReused,
    StoredEffect,
    app_scope,
    call_digest,
    claimed_doc_create,
    doc_create_key,
    interrupted,
    keep_doc_create,
    key_reused,
)
from app.agents.tools.execute.exposure import exposure_refusal, ticket_refusal
from app.agents.tools.execute.resolver import ResolvedTool, resolve_tool
from app.agents.tools.execute.schema_notation import inline_local_refs, render_args_budgeted
from app.agents.tools.execute.tool_info import args_schema_of
from app.agents.tools.invalid_arguments import invalid_argument_lines
from app.agents.tools.invocation import ViaExecute, invoke_tool
from app.constants.execute import (
    ARGS_SCHEMA_MAX_CHARS,
    DOC_CREATE_TOOLS,
    TICKET_APPROVE_NAME,
    TICKET_EXECUTED_RECEIPT,
    TICKET_NAMES,
    TICKET_REVOKE_NAME,
)
from app.constants.llm import TOOL_EXECUTION_TIMEOUT_SECONDS, TOOL_TIMEOUT_EXEMPT_TOOLS
from app.constants.log_tags import LogTag
from app.memory.user_time import stored_home_timezone
from app.models.agent_config import read_agent_configurable
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.execute_models import (
    AccountChoice,
    AllowedEffect,
    ApprovalLink,
    ConnectedApp,
    DispatchError,
    DispatchErrorKind,
    Exposure,
    TicketData,
)
from app.models.json_schema_models import JsonSchemaNode
from app.models.workflow_execution_models import envelope_failure
from app.services.analytics_service import capture
from app.services.tool_shape_service import record_observed_shape
from app.utils.prometheus_registry import register_once
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import ToolExecuteFailed
from shared.py.wide_events import log, spawn_logged_task

_INT_STR_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_STR_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)$")
_NAIVE_ISO_DT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?$")

# Health metric of the proxy migration: invalid_args/ok is the
# retries-per-successful-action ratio. Charted in Grafana; labels are the
# closed outcome set below, never tool names (unbounded cardinality).
_EXECUTE_DISPATCH_TOTAL = register_once(
    "gaia_execute_dispatch_total",
    lambda: Counter(
        "gaia_execute_dispatch_total",
        "Proxied tool dispatches by outcome",
        ["outcome"],
    ),
)


class ToolExecutionResult(BaseModel):
    """Outcome of one proxied tool run; ``output`` is the tool's own payload."""

    ok: bool
    resolved_name: str
    # Tool outputs are genuinely schemaless here — each integration returns its
    # own shape and the proxy must pass it through unaltered (boundary, item 8).
    output: Any = None
    error: DispatchError | None = None
    # The account the call ran as, named only when the user has several on that integration.
    account: str | None = None
    # An outside app's call waiting on the user's approval in GAIA (error kind approval_pending).
    approval: ApprovalLink | None = None
    # True when the resolved tool came from an external integration (Composio/MCP), never for tickets/internals.
    is_integration: bool = False


async def dispatch_config_for(
    user_id: str,
    run_config: RunnableConfig | None = None,
    *,
    stream_id: str | None = None,
    workflow_id: str | None = None,
    subagent_id: str | None = None,
    idempotency_key: str | None = None,
) -> RunnableConfig:
    """Return a run config carrying the caller's identity in configurable and metadata.

    Layered onto run_config inside a graph run, so the tool keeps that run's stream writer and surface.
    stream_id and workflow_id name the run an off-graph call belongs to; idempotency_key is an outside
    app's name for the call, claimed like an in-graph call id so a repeat answers from the first run.
    With no zone on the run, the home timezone comes from the profile, left out when it does not parse.
    """
    config: RunnableConfig = run_config.copy() if run_config is not None else {}
    run = {
        key: value
        for key, value in (
            ("stream_id", stream_id),
            ("workflow_id", workflow_id),
            ("subagent_id", subagent_id),
            ("execute_call_id", idempotency_key),
        )
        if value
    }
    if not read_agent_configurable(config).user_timezone:
        stored = await stored_home_timezone(user_id)
        if stored is not None:
            run["user_timezone"] = stored.value
    config["configurable"] = {**config.get("configurable", {}), "user_id": user_id, **run}
    config["metadata"] = {**config.get("metadata", {}), "user_id": user_id}
    return config


@dataclass(frozen=True)
class ToolSpace:
    """What one caller may reach through the proxy, and what it may do there.

    effect is the caller's grant (the run, the sandbox token, an OAuth grant).
    integration_only is the sandbox route's scope: internal tools need graph runtime
    the route doesn't have, and excluding them narrows what a leaked token can reach.
    tool_names is a subagent's complete legitimate space (its toolkit, its MCP tools,
    the internals); any resolved tool outside it is refused, so a scoped subagent
    cannot reach another integration on demand. None is the executor's space: the
    whole registry. exposure is EXTERNAL for an outside app, which reaches only the
    tools exposed to it (see exposure.py); app names that app, and only its space has one.
    """

    effect: AllowedEffect
    exposure: Exposure
    integration_only: bool = False
    tool_names: Container[str] | None = None
    # Worker-only tools blocked from this surface while still allowing on-demand Composio/MCP tools.
    excluded_tool_names: frozenset[str] = frozenset()
    app: ConnectedApp | None = None
    # Enforces the user's HIL approval policy on script/runtime surfaces (sandbox_execute,
    # batch_read, run_read_script) so approval-requiring calls can never run silently.
    enforce_hil_policy: bool = False

    def __post_init__(self) -> None:
        if (self.exposure is Exposure.EXTERNAL) != (self.app is not None):
            raise ValueError("An outside app's tool space names its app, and no other space does.")


#: How each kind of caller finds a tool's exact name, and reads the schema its data must match.
_FIND_TOOL_HINT: dict[Exposure, str] = {
    Exposure.INTERNAL: (
        "The name must be an exact tool name. Discover tools with "
        "retrieve_tools(query=...) and use the name it returns verbatim."
    ),
    Exposure.EXTERNAL: (
        "The name must be an exact tool name. Find tools with search_tools(query=...) "
        "and use the name it returns verbatim."
    ),
}


async def _refusal(
    user_id: str | None, resolved: ResolvedTool, space: ToolSpace
) -> DispatchError | None:
    """Refuse a tool outside the caller's reach, then one outside its allowed effect."""
    if space.exposure is Exposure.EXTERNAL and (
        refusal := await exposure_refusal(user_id, resolved)
    ):
        log.warning(
            f"{LogTag.TOOL} execute: tool refused to an outside app",
            tool_name=resolved.name,
            reason=str(refusal.kind),
        )
        return refusal
    if space.integration_only and not resolved.is_integration:
        log.warning(
            f"{LogTag.TOOL} execute: internal tool refused on integration-only surface",
            tool_name=resolved.name,
        )
        return DispatchError(
            kind=DispatchErrorKind.INTERNAL_TOOL,
            detail=f"'{resolved.name}' is an internal tool, not an integration tool.",
            hint=(
                "Sandbox scripts can only call integration tools (Gmail, GitHub, "
                "Notion, MCP, ...). Use internal tools from the conversation instead."
            ),
        )
    if resolved.name in space.excluded_tool_names:
        log.warning(
            f"{LogTag.TOOL} execute: worker-only tool refused on restricted surface",
            tool_name=resolved.name,
        )
        return DispatchError(
            kind=DispatchErrorKind.OUT_OF_SCOPE,
            detail=f"'{resolved.name}' is not available on this surface.",
            hint=(
                "This tool runs only on the background worker. Do not retry it via execute; "
                "delegate this task with call_executor instead."
            ),
        )
    if space.tool_names is not None and resolved.name not in space.tool_names:
        log.warning(
            f"{LogTag.TOOL} execute: tool refused outside the calling agent's tool space",
            tool_name=resolved.name,
        )
        return DispatchError(
            kind=DispatchErrorKind.OUT_OF_SCOPE,
            detail=f"'{resolved.name}' is not available inside this subagent.",
            hint=(
                "It belongs to the main executor, not this subagent. Do not retry it; "
                "finish your task here and let the executor handle it."
            ),
        )
    return await effect_refusal(space.effect, resolved.name, resolved)


def _caller(space: ToolSpace, config: RunnableConfig) -> Exposure:
    """Return who reads the call's answer: a GAIA run in its conversation, an app's ask included, or the app itself."""
    return Exposure.INTERNAL if read_agent_configurable(config).conversation_id else space.exposure


async def _ticket_or_refuse(
    tool_name: str,
    user_id: str | None,
    data: dict[str, object],
    config: RunnableConfig,
    space: ToolSpace,
) -> ToolExecutionResult:
    """Run a ticket call, or refuse it to a caller that may not redeem one."""
    refusal = await _ticket_refusal(tool_name, space, config)
    if refusal is not None:
        return _failure(user_id, tool_name, refusal)
    return await _dispatch_ticket(user_id=user_id, tool_name=tool_name, data=data, config=config)


async def _ticket_refusal(
    tool_name: str, space: ToolSpace, config: RunnableConfig
) -> DispatchError | None:
    """Refuse a ticket operation to a caller with no conversation, or one that may only read."""
    if _caller(space, config) is Exposure.EXTERNAL:
        # Approving a ticket redeems a write the user has not approved to this app.
        log.warning(
            f"{LogTag.TOOL} execute: ticket operation refused to an outside app",
            tool_name=tool_name,
        )
        return ticket_refusal(tool_name)
    if space.integration_only:
        # Tickets need a conversation (owner/caller checks) the sandbox
        # route deliberately withholds: without it every ticket call
        # misses, so refuse loudly instead of failing silently downstream.
        log.warning(
            f"{LogTag.TOOL} execute: ticket operation refused on integration-only surface",
            tool_name=tool_name,
        )
        return DispatchError(
            kind=DispatchErrorKind.INTERNAL_TOOL,
            detail=f"'{tool_name}' is a conversation ticket, not an integration tool.",
            hint="Approve, revoke, and redeem only from the conversation, never from a sandbox script.",
        )
    # approve redeems a stored write, so a read-only caller is refused the ticket itself.
    return await effect_refusal(space.effect, tool_name, None)


@dataclass(frozen=True)
class _Call:
    """One proxied call as dispatch admits it: who asks, for what, as which account."""

    user_id: str | None
    resolved: ResolvedTool
    data: dict[str, object]
    account: str | None
    space: ToolSpace
    config: RunnableConfig


def _doc_account_segment(choice: AccountChoice | None) -> str:
    """The producing account's segment of a doc-create key ("" when unresolved)."""
    if choice is None:
        return ""
    return choice.selection.connected_account_id


async def _doc_create_guard(
    user_id: str | None,
    resolved_name: str,
    validated: dict[str, object],
    config: RunnableConfig,
    account_id: str = "",
    *,
    is_integration: bool = False,
) -> tuple[str | None, ToolExecutionResult | None]:
    """Return (create key, earlier result): a re-fired workflow reuses its document.

    The earlier result is an ok result, so the call's own claim keeps it like a run.
    """
    if resolved_name not in DOC_CREATE_TOOLS or not user_id:
        return None, None
    workflow_id = read_agent_configurable(config).workflow_id
    if not workflow_id:
        return None, None
    doc_key = doc_create_key(user_id, workflow_id, resolved_name, validated, account_id)
    prior = await claimed_doc_create(doc_key)
    if prior is None:
        return doc_key, None
    log.set_ns("execute", tool=resolved_name, outcome="doc_create_reused")
    result = ToolExecutionResult(
        ok=True,
        resolved_name=resolved_name,
        output=prior.output,
        account=prior.account,
        is_integration=is_integration,
    )
    return doc_key, result


async def dispatch_tool(
    *,
    user_id: str | None,
    tool_name: str,
    data: dict[str, object],
    config: RunnableConfig,
    account: str | None = None,
    space: ToolSpace,
) -> ToolExecutionResult:
    """Run one proxied tool, as the named connected account (the primary when None).

    space is the caller's reach and allowed effect (see ToolSpace).
    """
    if tool_name in TICKET_NAMES:
        return await _ticket_or_refuse(tool_name, user_id, data, config, space)
    resolved = await resolve_tool(user_id, tool_name)
    if resolved is None:
        log.warning(f"{LogTag.TOOL} execute: unknown tool", tool_name=tool_name)
        return _failure(
            user_id,
            tool_name,
            DispatchError(
                kind=DispatchErrorKind.UNKNOWN_TOOL,
                detail=f"Unknown tool '{tool_name}'.",
                hint=_FIND_TOOL_HINT[_caller(space, config)],
            ),
        )
    refusal = await _refusal(user_id, resolved, space)
    if refusal is not None:
        return _failure(user_id, resolved.name, refusal)
    validated = _validate_args(resolved.tool, data, config)
    if isinstance(validated, DispatchError):
        log.warning(
            f"{LogTag.TOOL} execute: args failed schema validation", tool_name=resolved.name
        )
        return _failure(user_id, resolved.name, validated)
    call = _Call(user_id, resolved, validated, account, space, config)
    claim = _effect_claim(call)
    if claim is None:
        return await _run(call)
    return await _run_claimed(call, claim)


async def _run_claimed(call: _Call, claim: EffectClaim) -> ToolExecutionResult:
    """Run the call under its claim: a result is kept, a known failure gives the claim back.

    An earlier run's result answers before the account is chosen: that account may have
    expired since, and the call it answers already ran. A timeout, or a run cut off
    (cancelled, crashed), leaves the claim in flight: its effect is unknown.
    """
    earlier = await _earlier_run(claim, call)
    if earlier is not None:
        return earlier
    try:
        result = await _run(call)
    except Exception:
        # A raise, or a pause for approval, before or instead of acting: a retry decides afresh.
        await claim.release()
        raise
    if result.ok:
        await claim.keep(StoredEffect.of(result.resolved_name, result.output, result.account))
    elif result.error is None or result.error.kind is not DispatchErrorKind.TIMEOUT:
        await claim.release()
    return result


async def _run(call: _Call) -> ToolExecutionResult:
    """Run an admitted call as the account it names, once approval policy permits it."""
    user_id, resolved_name = call.user_id, call.resolved.name
    if (hil_refusal := await _script_hil_refusal(call)) is not None:
        return _failure(user_id, resolved_name, hil_refusal)
    choice = await choose_account(user_id, resolved_name, call.account)
    if isinstance(choice, DispatchError):
        log.warning(f"{LogTag.TOOL} execute: account not usable", tool_name=resolved_name)
        return _failure(user_id, resolved_name, choice)
    if call.space.app is not None and (answered := await _app_approval(call)):
        return answered

    # Logical create-once: a re-fired workflow re-asks for the same document
    # under a fresh call id, which the per-call claim cannot see.
    doc_key, prior_result = await _doc_create_guard(
        user_id,
        resolved_name,
        call.data,
        call.config,
        _doc_account_segment(choice),
        is_integration=call.resolved.is_integration,
    )
    if prior_result is not None:
        return prior_result

    # Named before the run so a propagated infrastructure failure still says
    # which tool it was; the ok outcome is stamped only once the invoke has
    # actually returned.
    log.set_ns("execute", tool=resolved_name)
    if choice is not None:
        log.set_ns(
            "execute",
            connected_account_id=choice.selection.connected_account_id,
            account_is_primary=choice.is_primary,
        )
    try:
        output = await _invoke_bounded(call.resolved, call.data, call.config, choice)
    except ValidationError as e:
        return _failure(user_id, resolved_name, _invalid_args_error(call.resolved.tool, e))
    except TimeoutError:
        # The only failure whose effect is unknown — the provider may have
        # applied it after we stopped waiting. Bounded here so the model gets
        # this structured error; see TOOL_TIMEOUT_BACKSTOP_BUFFER_SECONDS.
        return _failure(
            user_id,
            resolved_name,
            DispatchError(
                kind=DispatchErrorKind.TIMEOUT,
                detail=(
                    f"'{resolved_name}' did not return within {TOOL_EXECUTION_TIMEOUT_SECONDS}s."
                ),
                hint=(
                    "The operation may or may not have completed on the provider side. "
                    "Verify its effect before retrying — an identical retry can duplicate it."
                ),
            ),
        )
    log.set_ns("execute", outcome="ok")

    if call.resolved.is_integration:
        # Observed-shape learning rides every real response; fire-and-forget so
        # it can never slow or fail the dispatch it learns from.
        spawn_logged_task(
            "record_tool_output_shape",
            record_observed_shape(
                resolved_name, output, integration_id=call.resolved.mcp_integration_id
            ),
            tool_name=resolved_name,
        )

    _EXECUTE_DISPATCH_TOTAL.labels(outcome="ok").inc()
    if user_id:
        # The one TOOL_USED per proxied run, attributed to the real tool with
        # via="execute" (the middleware emitter skips calls named execute for
        # this reason: one action, one event, one emitter).
        capture(UserId(user_id), tool_used(resolved_name, choice))

    account = choice.display_name if choice is not None and choice.account_count > 1 else None
    if doc_key is not None:
        await _keep_completed_create(
            doc_key, StoredEffect.of(resolved_name, output, account), output
        )
    return ToolExecutionResult(
        ok=True,
        resolved_name=resolved_name,
        output=output,
        account=account,
        is_integration=call.resolved.is_integration,
    )


async def _keep_completed_create(doc_key: str, effect: StoredEffect, output: object) -> None:
    """Keep a completed create under its logical key; a failure envelope is not one.

    A provider failure returned as a normal result (a dead account answers
    {"successful": false, ...}) kept here would answer later re-fires with the
    failure for the claim's whole TTL. A failed keep is logged loud but never
    fails the call: the document exists, and failing would invite a duplicate.
    """
    if envelope_failure(output) is not None:
        return
    try:
        await keep_doc_create(doc_key, effect)
    except Exception as e:
        log.error(
            f"{LogTag.TOOL} execute: doc-create claim could not be kept",
            tool_name=effect.resolved_name,
            error_type=type(e).__name__,
            error=str(e),
        )


async def _invoke_bounded(
    resolved: ResolvedTool,
    validated: dict[str, object],
    config: RunnableConfig,
    choice: AccountChoice | None,
) -> object:
    """Run the tool within the execution bound; raises TimeoutError past it."""
    # Long-running orchestration tools manage their own lifecycles — the same
    # exemption the in-graph node applies, read from the same constant so a
    # proxied call is never bounded more tightly than a direct one.
    bound = None if resolved.name in TOOL_TIMEOUT_EXEMPT_TOOLS else TOOL_EXECUTION_TIMEOUT_SECONDS
    async with asyncio.timeout(bound):
        return await invoke_tool(
            resolved.tool,
            validated,
            with_account(config, choice),
            via=ViaExecute(choice.account_id if choice is not None else None),
        )


async def _earlier_run(claim: EffectClaim, call: _Call) -> ToolExecutionResult | None:
    """Claim the call; return what an earlier run of it left, or None when this run is its first."""
    user_id, resolved_name = call.user_id, call.resolved.name
    try:
        earlier = await claim.take()
    except EffectInterrupted:
        return _failure(
            user_id, resolved_name, interrupted(resolved_name, _caller(call.space, call.config))
        )
    except EffectKeyReused:
        log.warning(
            f"{LogTag.TOOL} execute: call id reused for another call", tool_name=resolved_name
        )
        return _failure(user_id, resolved_name, key_reused(resolved_name))
    if earlier is None:
        return None
    log.set_ns("execute", tool=resolved_name, outcome="replayed")
    return ToolExecutionResult(
        ok=True,
        resolved_name=earlier.resolved_name,
        output=earlier.output,
        account=earlier.account,
        is_integration=call.resolved.is_integration,
    )


def _effect_claim(call: _Call) -> EffectClaim | None:
    """Return the call's claim on its id, within its outside app's grant and user or its run's thread.

    The id is an in-graph call's tool call id, or an outside app's idempotency key. None for a
    call with no id, and off the graph for GAIA's own callers (the sandbox route).
    """
    configurable = read_agent_configurable(call.config)
    call_id = configurable.execute_call_id
    if call_id is None:
        return None
    digest = call_digest(call.resolved.name, call.data, call.account)
    if call.space.app is not None:
        scope = app_scope(call.space.app.grant_id, call.user_id)
        return EffectClaim(scope=scope, call_id=call_id, call_digest=digest)
    if configurable.thread_id is None:
        return None
    return EffectClaim(scope=configurable.thread_id, call_id=call_id, call_digest=digest)


async def _script_hil_refusal(call: _Call) -> DispatchError | None:
    """Refuse approval-requiring calls on non-interactive script/runtime surfaces."""
    if not call.space.enforce_hil_policy or call.space.app is not None or call.user_id is None:
        return None
    from app.services.hil.policy import (  # noqa: PLC0415 -- the HIL gate reaches dispatch; a top-level import closes that cycle
        call_policy,
    )

    async def _tool_loader() -> BaseTool:
        return call.resolved.tool

    policy = await call_policy(call.user_id, call.resolved.name, call.data, _tool_loader)
    if policy == "allow":
        return None
    log.warning(
        f"{LogTag.TOOL} execute: approval-requiring tool refused on script surface",
        tool_name=call.resolved.name,
        policy=policy,
    )
    return DispatchError(
        kind=DispatchErrorKind.APPROVAL_PENDING,
        detail=(
            f"'{call.resolved.name}' requires user approval ({policy}) and cannot run "
            "from a script or read-only runtime."
        ),
        hint=(
            "Nothing ran. Call it directly through execute() from the conversation so "
            "GAIA's approval gate can ask the user."
        ),
    )


async def _app_approval(call: _Call) -> ToolExecutionResult | None:
    """Answer an outside app's call that needs the user's approval in GAIA; None when it may run now."""
    from app.services.hil.connected_app import (  # noqa: PLC0415 -- the HIL gate reaches dispatch; a top-level import closes that cycle
        AppCall,
        AppPending,
        app_call_verdict,
    )

    if call.space.app is None or call.user_id is None:
        raise ValueError("Only an outside app's call, made for a user, is asked in GAIA.")
    verdict = await app_call_verdict(
        AppCall(
            user_id=call.user_id,
            app=call.space.app,
            resolved=call.resolved,
            args=call.data,
            account=call.account,
            config=call.config,
        )
    )
    if verdict is None:
        return None
    if isinstance(verdict, AppPending):
        return _failure(call.user_id, call.resolved.name, verdict.error, approval=verdict.link)
    if isinstance(verdict, DispatchError):
        return _failure(call.user_id, call.resolved.name, verdict)
    return verdict


async def _dispatch_ticket(
    *,
    user_id: str | None,
    tool_name: str,
    data: dict[str, object],
    config: RunnableConfig,
) -> ToolExecutionResult:
    """Honor a ticket operation (approve/revoke) on a ledger row.

    Runs BEFORE resolution: ticket names are control-plane, not provider
    tools, so they bypass the registry, the catalog, and the caller's tool
    space. Enforcement lives at the row (owner-or-executor, conversation and
    user match) — the same checks the old revoke_tool applied. Refusals are
    answers, not failures: they return ``ok=True`` with the refusal as the
    output, so the model reads them instead of tripping the failure metric.
    """
    from app.services.hil.ledger_decide import (  # noqa: PLC0415 -- ledger_decide reaches the registry via dispatch; a top-level import closes that cycle
        redeem_approved,
        revoke_ticket,
    )

    configurable: AgentConfigurable = agent_configurable(config)
    caller = str(configurable.get("thread_id") or "")
    ticket_user = str(configurable.get("user_id") or user_id or "")
    conversation_id = str(configurable.get("conversation_id") or "")
    ticket: TicketData = cast(TicketData, data)
    approval_id = ticket.get("id")
    if not isinstance(approval_id, str) or not approval_id:
        return ToolExecutionResult(
            ok=True,
            resolved_name=tool_name,
            output=f'Error: name the ticket. {tool_name} needs data {{"id": "<approval_id>"}}.',
        )
    if tool_name == TICKET_APPROVE_NAME:
        result = await redeem_approved(
            approval_id,
            user_id=ticket_user,
            conversation_id=conversation_id,
            caller=caller,
            run_config=config,
        )
        text = (
            TICKET_EXECUTED_RECEIPT.format(approval_id=approval_id, action=result.action)
            + result.detail
            if result.ok
            else f"Error: could not run '{approval_id}': {result.detail}"
        )
    elif tool_name == TICKET_REVOKE_NAME:
        text = await revoke_ticket(
            approval_id,
            user_id=ticket_user,
            conversation_id=conversation_id,
            caller=caller,
        )
    else:
        # Unreachable: dispatch_tool only routes TICKET_NAMES here. Loud if
        # that ever changes, so a new ticket name cannot fall through silent.
        raise ValueError(f"Unknown ticket operation '{tool_name}'.")
    _EXECUTE_DISPATCH_TOTAL.labels(outcome="ok").inc()
    return ToolExecutionResult(ok=True, resolved_name=tool_name, output=text)


def _failure(
    user_id: str | None,
    tool_name: str,
    error: DispatchError,
    *,
    approval: ApprovalLink | None = None,
) -> ToolExecutionResult:
    """A predictable dispatch failure — counted, captured, then returned.

    Failure is its own event, never a missing one: retries-per-success is only
    computable if the numerator is recorded as reliably as the denominator.
    """
    _EXECUTE_DISPATCH_TOTAL.labels(outcome=str(error.kind)).inc()
    log.set_ns("execute", tool=tool_name, outcome=str(error.kind))
    if user_id:
        capture(UserId(user_id), ToolExecuteFailed(tool_name=tool_name, reason=str(error.kind)))
    return ToolExecutionResult(ok=False, resolved_name=tool_name, error=error, approval=approval)


def _invalid_args_error(tool: BaseTool, exc: ValidationError) -> DispatchError:
    """Build a structured INVALID_ARGS correction naming each failing field and the tool's schema."""
    return DispatchError(
        kind=DispatchErrorKind.INVALID_ARGS,
        detail=invalid_argument_lines(exc.errors()),
        hint=(
            f"Nothing ran. Fix `data` and retry once. {tool.name} takes (? = optional):\n"
            f"{render_args_budgeted(args_schema_of(tool), ARGS_SCHEMA_MAX_CHARS)}"
        ),
    )


def _schema_arms(node: JsonSchemaNode) -> list[JsonSchemaNode]:
    arms: list[JsonSchemaNode] = [node]
    for union_key in ("anyOf", "oneOf"):
        variants = node.get(union_key)
        if isinstance(variants, list):
            for variant in variants:
                if isinstance(variant, dict):
                    arms.append(cast(JsonSchemaNode, variant))
    return arms


def _allows_null(node: JsonSchemaNode) -> bool:
    arms: list[JsonSchemaNode] = _schema_arms(node)
    for arm in arms:
        type_ = arm.get("type")
        if type_ == "null" or (isinstance(type_, list) and "null" in type_):
            return True
    return False


def _allowed_types(node: JsonSchemaNode) -> set[str]:
    found: set[str] = set()
    arms: list[JsonSchemaNode] = _schema_arms(node)
    for arm in arms:
        type_ = arm.get("type")
        if isinstance(type_, str) and type_ != "null":
            found.add(type_)
        elif isinstance(type_, list):
            found.update(t for t in type_ if t != "null")
    return found


def _is_string_array_schema(node: JsonSchemaNode) -> bool:
    arms: list[JsonSchemaNode] = _schema_arms(node)
    for arm in arms:
        type_ = arm.get("type")
        is_array = type_ == "array" or (isinstance(type_, list) and "array" in type_)
        if not is_array:
            continue
        items = arm.get("items")
        if isinstance(items, dict) and "string" in _allowed_types(cast(JsonSchemaNode, items)):
            return True
    return False


def _has_datetime_format(node: JsonSchemaNode) -> bool:
    arms: list[JsonSchemaNode] = _schema_arms(node)
    return any(arm.get("format") == "date-time" for arm in arms)


def _coerce_datetime_str(value: str, user_tz: Timezone | None) -> str:
    if user_tz is None or not _NAIVE_ISO_DT_RE.match(value):
        return value
    try:
        parsed_dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    if parsed_dt.tzinfo is not None:
        return value
    return parsed_dt.replace(tzinfo=user_tz.tzinfo).isoformat()


def _coerce_scalar_str(value: str, types: set[str]) -> object:
    stripped = value.strip()
    if "boolean" in types and stripped.lower() in ("true", "false"):
        return stripped.lower() == "true"
    if "integer" in types and _INT_STR_RE.match(stripped):
        return int(stripped)
    if "number" in types and _FLOAT_STR_RE.match(stripped):
        return float(stripped)
    return value


def _coerce_value_for_schema(
    value: object,
    prop: JsonSchemaNode,
    user_tz: Timezone | None,
) -> object:
    if not isinstance(value, str):
        return value
    if _has_datetime_format(prop):
        value = _coerce_datetime_str(value, user_tz)
    types = _allowed_types(prop)
    if "string" in types:
        return value
    if _is_string_array_schema(prop):
        return [value]
    return _coerce_scalar_str(value, types)


def _coerce_args(
    json_schema: dict[str, JsonValue],
    data: dict[str, object],
    config: RunnableConfig | None,
) -> dict[str, object]:
    """Apply safe, lossless schema-guided boundary coercions on a copy of data."""
    resolved: JsonSchemaNode = cast(JsonSchemaNode, inline_local_refs(json_schema))
    raw_props = resolved.get("properties")
    if not isinstance(raw_props, dict):
        return dict(data)
    raw_required = resolved.get("required")
    required = set(raw_required) if isinstance(raw_required, list) else set()
    raw_tz = read_agent_configurable(config).user_timezone if config is not None else None
    user_tz = Timezone.try_parse(raw_tz) if raw_tz else None

    coerced: dict[str, object] = {}
    for key, value in data.items():
        prop = raw_props.get(key)
        if not isinstance(prop, dict):
            coerced[key] = value
            continue
        prop_node: JsonSchemaNode = cast(JsonSchemaNode, prop)
        if value is None and key not in required and not _allows_null(prop_node):
            continue
        coerced[key] = _coerce_value_for_schema(value, prop_node, user_tz)
    return coerced


def _validate_args(
    tool: BaseTool,
    data: dict[str, object],
    config: RunnableConfig | None = None,
) -> dict[str, object] | DispatchError:
    """Validate and safely coerce data against the tool's schema, or return INVALID_ARGS.

    Provider-side constrained decoding is gone under the proxy — this check
    applies safe lossless boundary coercions first and fails loud on real errors.
    """
    schema = tool.tool_call_schema
    if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
        if isinstance(schema, dict) and "properties" in schema:
            return _coerce_args(cast("dict[str, JsonValue]", schema), data, config)
        return data
    coerced = _coerce_args(args_schema_of(tool), data, config)
    try:
        model = schema.model_validate(coerced)
    except ValidationError as e:
        return _invalid_args_error(tool, e)
    # exclude_unset so tool-side defaults stay the tool's own — mirrors the
    # bind path, which forwards only the args the model actually supplied.
    return cast("dict[str, object]", model.model_dump(mode="json", exclude_unset=True))
