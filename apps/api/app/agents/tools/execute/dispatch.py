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
from typing import Any, TypedDict, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.errors import GraphBubbleUp
from prometheus_client import Counter
from pydantic import BaseModel, ValidationError

from app.agents.tools.execute.account_choice import choose_account, tool_used, with_account
from app.agents.tools.execute.effect import effect_refusal
from app.agents.tools.execute.effect_claims import (
    EffectClaim,
    EffectInterrupted,
    StoredEffect,
    claimed_doc_create,
    doc_create_key,
    keep_doc_create,
)
from app.agents.tools.execute.exposure import exposure_refusal, ticket_refusal
from app.agents.tools.execute.resolver import ResolvedTool, resolve_tool
from app.agents.tools.invalid_arguments import invalid_argument_lines
from app.agents.tools.invocation import ViaExecute, invoke_tool
from app.constants.execute import (
    DOC_CREATE_TOOLS,
    TICKET_APPROVE_NAME,
    TICKET_EXECUTED_RECEIPT,
    TICKET_NAMES,
    TICKET_REVOKE_NAME,
)
from app.constants.llm import TOOL_EXECUTION_TIMEOUT_SECONDS, TOOL_TIMEOUT_EXEMPT_TOOLS
from app.constants.log_tags import LogTag
from app.models.agent_config import read_agent_configurable
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.execute_models import (
    AccountChoice,
    AllowedEffect,
    DispatchError,
    DispatchErrorKind,
    Exposure,
)
from app.models.workflow_execution_models import envelope_failure
from app.services.analytics_service import capture
from app.services.tool_shape_service import record_observed_shape
from app.utils.prometheus_registry import register_once
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import ToolExecuteFailed
from shared.py.wide_events import log, spawn_logged_task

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


class _TicketData(TypedDict, total=False):
    """A ticket operation's data as the model sent it; unvalidated, hence object."""

    id: object


def dispatch_config_for(
    user_id: str,
    run_config: RunnableConfig | None = None,
    *,
    stream_id: str | None = None,
    workflow_id: str | None = None,
    subagent_id: str | None = None,
) -> RunnableConfig:
    """Run config carrying the caller's identity in configurable AND metadata, which wrappers split.

    Layered onto run_config when the call happens inside a graph run, so the tool
    keeps that run's stream writer, stream and surface; a ledger redeem without it
    crashed on get_stream_writer. stream_id and workflow_id name the run a call
    outside any graph (a sandbox script's callback) belongs to, so a workflow
    run's call lands in its record.
    """
    config: RunnableConfig = run_config.copy() if run_config is not None else {}
    run = {
        key: value
        for key, value in (
            ("stream_id", stream_id),
            ("workflow_id", workflow_id),
            ("subagent_id", subagent_id),
        )
        if value
    }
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
    tools exposed to it (see exposure.py).
    """

    effect: AllowedEffect
    integration_only: bool = False
    tool_names: Container[str] | None = None
    exposure: Exposure = Exposure.INTERNAL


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


async def _ticket_or_refuse(
    tool_name: str,
    user_id: str | None,
    data: dict[str, object],
    config: RunnableConfig,
    space: ToolSpace,
) -> ToolExecutionResult:
    """Run a ticket call, or refuse it to a caller that may not redeem one."""
    refusal = await _ticket_refusal(tool_name, space)
    if refusal is not None:
        return _failure(user_id, tool_name, refusal)
    return await _dispatch_ticket(user_id=user_id, tool_name=tool_name, data=data, config=config)


async def _ticket_refusal(tool_name: str, space: ToolSpace) -> DispatchError | None:
    """Refuse a ticket operation to a caller with no conversation, or one that may only read."""
    if space.exposure is Exposure.EXTERNAL:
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
    """One proxied call as dispatch admits it: who asks, for what, as which account, under which claim."""

    user_id: str | None
    resolved: ResolvedTool
    data: dict[str, object]
    account: str | None
    space: ToolSpace
    claim: EffectClaim | None


async def _admit(
    call: _Call,
) -> tuple[dict[str, object], AccountChoice | None] | ToolExecutionResult:
    """Return the validated args and the account to act as, or the call's answer without running it.

    An earlier run's result answers before the account is chosen: that account may have
    expired since, and the call it answers already ran.
    """
    name = call.resolved.name
    refusal = await _refusal(call.user_id, call.resolved, call.space)
    if refusal is not None:
        return _failure(call.user_id, name, refusal)
    validated = _validate_args(call.resolved.tool, call.data)
    if isinstance(validated, DispatchError):
        log.warning(f"{LogTag.TOOL} execute: args failed schema validation", tool_name=name)
        return _failure(call.user_id, name, validated)
    if call.claim is not None and (earlier := await _earlier_run(call.claim, call.user_id, name)):
        return earlier
    choice = await choose_account(call.user_id, name, call.account)
    if isinstance(choice, DispatchError):
        log.warning(f"{LogTag.TOOL} execute: account not usable", tool_name=name)
        if call.claim is not None:
            await call.claim.release()
        return _failure(call.user_id, name, choice)
    return validated, choice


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
    claim: EffectClaim | None,
    account_id: str = "",
) -> tuple[str | None, ToolExecutionResult | None]:
    """Return (create key, earlier result): a re-fired workflow reuses its document."""
    if resolved_name not in DOC_CREATE_TOOLS or not user_id:
        return None, None
    workflow_id = read_agent_configurable(config).workflow_id
    if not workflow_id:
        return None, None
    doc_key = doc_create_key(user_id, workflow_id, resolved_name, validated, account_id)
    prior = await claimed_doc_create(doc_key)
    if prior is None:
        return doc_key, None
    if claim is not None:
        await claim.keep(prior)
    log.set_ns("execute", tool=resolved_name, outcome="doc_create_reused")
    result = ToolExecutionResult(
        ok=True, resolved_name=resolved_name, output=prior.output, account=prior.account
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
                hint=(
                    "The name must be an exact tool name. Discover tools with "
                    "retrieve_tools(query=...) and use the name it returns verbatim."
                ),
            ),
        )
    resolved_name = resolved.name
    claim = _effect_claim(config)
    admitted = await _admit(_Call(user_id, resolved, data, account, space, claim))
    if isinstance(admitted, ToolExecutionResult):
        return admitted
    validated, choice = admitted

    # Logical create-once: a re-fired workflow re-asks for the same document
    # under a fresh call id, which the per-call claim cannot see.
    doc_key, prior_result = await _doc_create_guard(
        user_id,
        resolved_name,
        validated,
        config,
        claim,
        _doc_account_segment(choice),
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
        output = await _invoke_bounded(resolved, validated, config, choice, claim)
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

    if resolved.is_integration:
        # Observed-shape learning rides every real response; fire-and-forget so
        # it can never slow or fail the dispatch it learns from.
        spawn_logged_task(
            "record_tool_output_shape",
            record_observed_shape(
                resolved_name, output, integration_id=resolved.mcp_integration_id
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
    effect = StoredEffect.of(resolved_name, output, account)
    if claim is not None:
        await claim.keep(effect)
    if doc_key is not None:
        await _keep_completed_create(doc_key, effect, output)
    return ToolExecutionResult(ok=True, resolved_name=resolved_name, output=output, account=account)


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
    claim: EffectClaim | None,
) -> object:
    """Run the tool within the execution bound; raises TimeoutError past it."""
    # Long-running orchestration tools manage their own lifecycles — the same
    # exemption the in-graph node applies, read from the same constant so a
    # proxied call is never bounded more tightly than a direct one.
    bound = None if resolved.name in TOOL_TIMEOUT_EXEMPT_TOOLS else TOOL_EXECUTION_TIMEOUT_SECONDS
    try:
        async with asyncio.timeout(bound):
            return await invoke_tool(
                resolved.tool,
                validated,
                with_account(config, choice),
                via=ViaExecute(choice.account_id if choice is not None else None),
            )
    except GraphBubbleUp:
        # Paused (an approval) before acting: the resumed call runs it for real.
        if claim is not None:
            await claim.release()
        raise


async def _earlier_run(
    claim: EffectClaim, user_id: str | None, resolved_name: str
) -> ToolExecutionResult | None:
    """Claim the call; return what an earlier run of it left, or None when this run is its first."""
    try:
        earlier = await claim.take()
    except EffectInterrupted:
        return _failure(user_id, resolved_name, _interrupted(resolved_name))
    if earlier is None:
        return None
    log.set_ns("execute", tool=resolved_name, outcome="replayed")
    return ToolExecutionResult(
        ok=True,
        resolved_name=earlier.resolved_name,
        output=earlier.output,
        account=earlier.account,
    )


def _effect_claim(config: RunnableConfig) -> EffectClaim | None:
    """Return the claim an in-graph call makes on its tool call id; None off the graph (the sandbox route)."""
    configurable = read_agent_configurable(config)
    if configurable.thread_id is None or configurable.execute_call_id is None:
        return None
    return EffectClaim(thread_id=configurable.thread_id, call_id=configurable.execute_call_id)


def _interrupted(resolved_name: str) -> DispatchError:
    return DispatchError(
        kind=DispatchErrorKind.INTERRUPTED,
        detail=f"'{resolved_name}' was sent before this run restarted, and its result was lost.",
        hint=(
            "It may or may not have taken effect. Check its effect with a read before "
            "running it again: an identical retry can duplicate it."
        ),
    )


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
    ticket: _TicketData = cast(_TicketData, data)
    approval_id = ticket.get("id")
    if not isinstance(approval_id, str) or not approval_id:
        return ToolExecutionResult(
            ok=True,
            resolved_name=tool_name,
            output=f'Name the ticket: {tool_name} needs data {{"id": "<approval_id>"}}.',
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
            else f"Could not run '{approval_id}': {result.detail}"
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


def _failure(user_id: str | None, tool_name: str, error: DispatchError) -> ToolExecutionResult:
    """A predictable dispatch failure — counted, captured, then returned.

    Failure is its own event, never a missing one: retries-per-success is only
    computable if the numerator is recorded as reliably as the denominator.
    """
    _EXECUTE_DISPATCH_TOTAL.labels(outcome=str(error.kind)).inc()
    log.set_ns("execute", tool=tool_name, outcome=str(error.kind))
    if user_id:
        capture(UserId(user_id), ToolExecuteFailed(tool_name=tool_name, reason=str(error.kind)))
    return ToolExecutionResult(ok=False, resolved_name=tool_name, error=error)


def _validate_args(tool: BaseTool, data: dict[str, object]) -> dict[str, object] | DispatchError:
    """``data`` coerced through the tool's model-facing schema, or the correction to return.

    Provider-side constrained decoding is gone under the proxy — this check is
    what stands in for it, so it fails loud naming each failing field.
    tool_call_schema drops the args the runtime injects (InjectedToolArg).
    """
    schema = tool.tool_call_schema
    if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
        # Dict-style JSON schemas (some MCP adapters) have no Pydantic model to
        # coerce through; the tool's own run performs its validation.
        return data
    try:
        model = schema.model_validate(data)
    except ValidationError as e:
        return DispatchError(
            kind=DispatchErrorKind.INVALID_ARGS,
            detail=invalid_argument_lines(e.errors()),
            hint=f"Fix `data` to match the {tool.name} schema shown by retrieve_tools, then retry.",
        )
    # exclude_unset so tool-side defaults stay the tool's own — mirrors the
    # bind path, which forwards only the args the model actually supplied.
    return model.model_dump(mode="json", exclude_unset=True)
