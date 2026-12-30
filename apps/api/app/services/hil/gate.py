"""The HIL approval gate: it decides whether a tool call may run, and never runs one.

One entry point, decide_tool_call. A call the user has not answered is asked in the
conversation log, registered on the ledger, and answered to the model as pending at
once; the decision wakes the work later, so nothing here pauses the run.

The gate orchestrates, not decides or renders: unpack (utils.py), resolve policy
(policy.py), judge intent (intent.py), publish the card (bridge.py), speak to the model
(prompts.py). Any failure denies the call: the gate fails closed. ask_once is the one way
a gated call is deduped and asked, so an outside app's call (connected_app.py) asks the same way.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
import json

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import Command
from pydantic import TypeAdapter, ValidationError
from pydantic_core import to_jsonable_python

from app.agents.tools.core.registry import get_tool_registry
from app.agents.tools.execute.dispatch import _validate_args
from app.agents.tools.execute.effect import effect_refusal, run_effect, writes_to_an_app
from app.agents.tools.execute.resolver import canonical_tool_name, resolve_tool
from app.agents.tools.tool_integration import tool_integration_id
from app.config.oauth_config import get_integration_by_tool_slug
from app.constants.browser import BROWSER_TOOLS
from app.constants.hil import (
    ASK_SENTENCES,
    HIL_APPROVAL_TIMEOUT_SECONDS,
    HIL_EXEMPT_TOOLS,
    HIL_STATUS_KWARG,
    RULE_SETTING_TOOLS,
    BackgroundOwner,
    HILToolMessageStatus,
    LedgerOwner,
    PermissionScope,
)
from app.constants.log_tags import LogTag
from app.db.repositories.approval_ledger import approval_ledger_repository, new_approval_id
from app.models.agent_config import ConversationLine
from app.models.agent_models import AgentConfigurable
from app.models.conversation_log_models import ApprovalRequested
from app.models.execute_models import AllowedEffect, DispatchError
from app.models.hil_models import (
    ApprovalDescription,
    ApprovalLedgerDocument,
    ApprovalProposal,
)
from app.models.typed_answer import TypedAnswer
from app.models.user_instructions_models import GLOBAL_INSTRUCTIONS_SCOPE
from app.services.analytics_service import capture
from app.services.conversation.work_log import (
    record_approval_decided,
    record_approval_requested,
    work_of_run,
)
from app.services.hil.bridge import (
    announce_approval,
)
from app.services.hil.connector_describe import describe_connector_call
from app.services.hil.connector_risk import (
    ConnectorCall,
    UnreadableConnectorCallError,
    read_connector_call,
)
from app.services.hil.containment import can_be_contained, only_tells_them
from app.services.hil.describe import describe_call, readable_args
from app.services.hil.draft_send import (
    DRAFT_SEND_APPS,
    SentMail,
    draft_digest,
    draft_send_call,
    read_sent_mail,
    shown_args,
)
from app.services.hil.errors import ApprovalRequestNotFoundError
from app.services.hil.fingerprint import approval_fingerprint
from app.services.hil.intent import (
    AssistantTurns,
    AutoContext,
    AutoHistory,
    IntentDecision,
    JudgedCall,
    assistant_lines,
    judge_intent,
    summarize_history,
)
from app.services.hil.jev_judge import JevIntentJudge
from app.services.hil.policy import (
    PolicyAllow,
    PolicyAsk,
    PolicyAuto,
    asks_every_time,
    gated_tool_object,
    resolve_policy,
)
from app.services.hil.preferences import get_hil_preferences
from app.services.hil.prompts import (
    APPS_READ_ONLY_REFUSAL_TEMPLATE,
    GATE_ERROR_TEMPLATE,
    READ_ONLY_GATED_REFUSAL_TEMPLATE,
    RULE_NOT_ASKED_REFUSAL,
)
from app.services.hil.reply_grammar import read_plain_reply
from app.services.hil.standing_permissions import permissions_reaching
from app.services.hil.tool_key import hil_call_key, mcp_tool_identity
from app.services.hil.utils import (
    GatedApproval,
    GatedCall,
    WhyAsked,
    configurable_of,
    is_proxied,
    prior_tool_calls,
    recent_assistant_turns,
    tool_description,
    tool_of,
    tool_schema,
    unpack_tool_call,
)
from app.services.hil.when import UserClock
from app.services.integrations.integration_accounts import get_account_record
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.user_instructions_service import get_all_instructions
from app.utils.general_utils import clip_text
from app.utils.narrowing import is_json_array
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.hil import HilDecisionSubmitted, HilStandingScope
from shared.py.approvals import ApprovalOutcome, HilAskReason, HilGuardSource, HilRunReason
from shared.py.wide_events import log

Handler = Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[str]]]

_INSTRUCTIONS_UNREADABLE_REASON = (
    "Your saved instructions could not be read, so this waits for you."
)
# The analytics name of where the permission that ran a call reaches.
_STANDING_SCOPE_EVENT: dict[PermissionScope, HilStandingScope] = {
    PermissionScope.TASK: "task",
    PermissionScope.APP: "app",
}
_PREVIEW_CHARS = 500
_CONVERSATION: TypeAdapter[list[ConversationLine]] = TypeAdapter(list[ConversationLine])
_MAIL_UNREADABLE_REASON = (
    "GAIA could not read the email this sends to check who it goes to, so this waits for you."
)
_TOOL_UNRESOLVED_REASON = (
    "GAIA could not tell which integration this call belongs to, so your saved "
    "instructions for it could not be checked and this waits for you."
)


@dataclass(frozen=True)
class GateContext:
    """The run's identity — who to ask, what they asked for, and whether we can ask."""

    stream_id: str
    user_id: str
    conversation_id: str
    # The user's own recent turns, oldest first, the live request last. May be empty on
    # entry paths with no user message; the intent judge treats that as unverifiable.
    user_messages: list[str]
    # A background run has no live client watching: its cards publish at once, not at the run's end.
    background: bool
    # Background owner parked on any approval this run registers, for the resume
    # driver: ("workflow"|"todo", the workflow/todo id). None on live runs,
    # which resume through the executor inbox instead of re-enqueueing.
    owner_run_type: BackgroundOwner | None = None
    owner_id: str | None = None
    # The chat the user lived before and in their turn, in order, inherited from comms:
    # what a bare "send it" answers, which a run started by that turn never said itself.
    conversation: tuple[ConversationLine, ...] = ()


async def _read_only_refusal(
    request: ToolCallRequest, call: GatedCall, configurable: AgentConfigurable
) -> ToolMessage | None:
    """Refuse a directly bound WRITE tool in a read-only run; a proxied call is dispatch's to refuse.

    The canonical tool is resolved by name, never read off the request: a scout binds
    row-sampled copies, and a proxied request's tool is the proxy.
    """
    allowed = run_effect(configurable)
    if allowed is AllowedEffect.READ_WRITE or is_proxied(request):
        return None
    try:
        resolved = await resolve_tool(configurable.get("user_id"), call.name)
    except Exception as e:  # an approval gate must fail closed
        log.error(
            f"{LogTag.HIL} Read-only check could not resolve the tool; denying",
            name=call.name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return _gate_error_message(call)
    # pragma: no mutate start — only READ_ONLY reaches here, and None refuses just as it does
    refusal = await effect_refusal(allowed, call.name, resolved)
    # pragma: no mutate end
    if refusal is None:
        return None
    return _tool_message(call, f"{refusal.detail} {refusal.hint}", "denied")


async def decide_tool_call(request: ToolCallRequest) -> ToolMessage | None:
    """HIL's verdict for one call: None clears it to run; a ToolMessage is its whole result.

    A gated call registers on the approval ledger and returns at once: the model is
    told it waits on the user, and the decision runs the action later, never this run.
    """
    call = unpack_tool_call(request)
    # Before every exemption: a read-only run reads, whatever the tool or the run's identity.
    configurable: AgentConfigurable = configurable_of(request)
    refused = await _read_only_refusal(request, call, configurable)
    if refused is not None:
        return refused
    try:
        # Dispatch runs a dashed name as its registry tool, so every rule below reads that tool's name.
        call = replace(call, name=await canonical_tool_name(configurable.get("user_id"), call.name))
    except Exception as e:  # an approval gate must fail closed
        log.error(
            f"{LogTag.HIL} Gate could not resolve the tool's name; denying",
            name=call.name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return _gate_error_message(call)
    if call.name in HIL_EXEMPT_TOOLS:
        return None

    context = read_gate_context(request)
    if context is None:
        # Fail closed: with no user there is no policy to resolve, so a gated call never runs.
        log.error(
            f"{LogTag.HIL} Gate refused a call with no run identity",
            tool_name=call.name,
        )
        return _gate_error_message(call)
    if (refusal := await _app_write_refusal(configurable, context, call)) is not None:
        return refusal
    return await _policy_verdict(request, configurable, context, call)


async def _app_write_refusal(
    configurable: AgentConfigurable, context: GateContext, call: GatedCall
) -> ToolMessage | None:
    """Refuse every call that could change an app when the run only reads from them; None clears it."""
    if not configurable.get("apps_read_only") or not await _changes_an_app(context.user_id, call):
        return None
    log.info(f"{LogTag.HIL} Apps-read-only run refused an app write", tool_name=call.name)
    return _tool_message(call, APPS_READ_ONLY_REFUSAL_TEMPLATE.format(tool=call.name), "denied")


async def _policy_verdict(
    request: ToolCallRequest,
    configurable: AgentConfigurable,
    context: GateContext,
    call: GatedCall,
) -> ToolMessage | None:
    """Decide the rule and policy verdict for a call no run-level restriction refused."""
    if call.name in RULE_SETTING_TOOLS and not await _user_asked_for_a_rule(request, context, call):
        log.info(
            f"{LogTag.HIL} Run refused a standing rule the user never asked for",
            tool_name=call.name,
        )
        return _tool_message(call, RULE_NOT_ASKED_REFUSAL, "denied")

    try:
        connector = await read_connector_call(context.user_id, call.name, call.args)
        policy = await resolve_policy(request, context.user_id, call.name, connector)
    except UnreadableConnectorCallError:
        # The model gets the schema's own correction; nothing the gate cannot read ever runs.
        return await _invalid_args_message(request, context.user_id, call) or _gate_error_message(
            call
        )
    except Exception as e:  # an approval gate must fail closed
        log.error(
            f"{LogTag.HIL} Gate policy check failed; denying",
            name=call.name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return _gate_error_message(call)

    if isinstance(policy, PolicyAllow):
        return None
    if configurable.get("read_only"):
        log.info(
            f"{LogTag.HIL} Read-only run refused a call that needs approval",
            tool_name=call.name,
            guarded_by=policy.guarded_by,
        )
        return _tool_message(
            call, READ_ONLY_GATED_REFUSAL_TEMPLATE.format(tool=call.name), "denied"
        )
    return await _decide_ledger(request, context, call, policy, connector)


async def _decide_ledger(
    request: ToolCallRequest,
    context: GateContext,
    call: GatedCall,
    policy: PolicyAsk | PolicyAuto,
    connector: ConnectorCall | None,
) -> ToolMessage | None:
    """Ledger verdict: register PENDING and return, or clear an auto-aligned call.

    Executor-free path: dedup against live rows, refuse same-run nag re-issues,
    else register and hand the model a pending id. Any failure fails closed
    (deny), never open. Returns None only for the auto-aligned case.
    """
    try:
        sent = await read_sent_mail(context.user_id, call)
        auto = await _auto_ledger_verdict(request, context, call, policy, sent)
        if auto.why is None:
            return None
        invalid = await _invalid_args_message(request, context.user_id, call)
        if invalid is not None:
            return invalid
        # Owner is the worker thread, stable across runs: subagent threads read
        # "<integration>_<conversation>", the executor "executor_<...>", so a
        # later turn of the same worker can revoke what it proposed.
        configurable: AgentConfigurable = configurable_of(request)
        answer = await ask_once(
            LedgerCall(
                user_id=context.user_id,
                conversation_id=context.conversation_id,
                call=call,
                sent=sent,
                tool=lambda: gated_tool_object(request, context.user_id, call.name),
                clock=run_clock(configurable_of(request)),
                owner_agent=str(configurable.get("thread_id") or "unknown"),
                stream_id=context.stream_id,
                background=context.background,
                why=auto.why,
                owner_run_type=context.owner_run_type,
                owner_id=context.owner_id,
                answered=configurable.get("answered") if context.owner_run_type else None,
                connector=connector,
            ),
            refuses=lambda denied: denied.proposing_run_id == context.stream_id,
            work=lambda _headline: work_of_run(
                context.conversation_id, context.user_id, context.stream_id
            ),
        )
        if isinstance(answer, Collapsed | Twinned):
            return _live_envelope_message(call, context, answer.row)
        if isinstance(answer, Refused):
            return _same_run_refusal_message(call, answer.row)
        # "allow" returned before this branch, so the only policies left are
        # the two that explain WHY this call is gated — the model deserves
        # that reason instead of a bare "do not retry".
        why = (
            "this tool needs the user's explicit approval"
            if isinstance(policy, PolicyAsk)
            else "auto-approve did not cover this call, so it needs the user's decision"
        )
        ap_id = answer.approval_id
        return _tool_message(
            call,
            f"PENDING {ap_id}: {answer.summary} queued — {why}. "
            f"{_pending_guidance(ap_id, background=context.background)}"
            f"{prior_denial_note(answer.prior)}{auto.note}",
            "pending",
        )
    except Exception as e:  # an approval gate must fail closed
        log.error(
            f"{LogTag.HIL} Ledger gate failed; denying",
            name=call.name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return _gate_error_message(call)


async def _user_asked_for_a_rule(
    request: ToolCallRequest, context: GateContext, call: GatedCall
) -> bool:
    """Whether the user's message that started this run asks for this standing rule.

    A bare approval word answers a card and asks for nothing, whatever a grant quotes. Only the
    user's own turns count, with no standing permission or history: nothing grants a rule but them.
    """
    if not context.user_messages or read_plain_reply(context.user_messages[-1]) is not None:
        return False
    try:
        # pragma: no mutate start — a rule tool's headline names no account and no time
        summary = describe_call(
            call.name, call.args, None, call.account, clock=run_clock(configurable_of(request))
        ).headline
        # pragma: no mutate end
        decision = await judge_intent(
            AutoContext(user_id=context.user_id),
            user_messages=context.user_messages,
            call=JudgedCall(
                tool_name=call.name,
                description=tool_description(tool_of(request)),
                args=call.args,
                summary=summary,
            ),
            prior_calls=[],
            judge=JevIntentJudge(),
        )
    except Exception as e:  # an approval gate must fail closed: unjudged is unasked
        log.error(
            f"{LogTag.HIL} Rule request judge failed; refusing the rule",
            name=call.name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return False
    return decision.outcome == "accept"


def _user_turns(raw: object) -> list[str]:
    """Return the user's turns, dropping whatever a malformed run config put among them."""
    return [turn for turn in raw if isinstance(turn, str)] if is_json_array(raw) else []


def read_gate_context(request: ToolCallRequest) -> GateContext | None:
    """Return the run's approval identity, or None when the user cannot be identified.

    A background run is returned with the workflow or todo that owns it, so its decision
    wakes that work. Only a run missing an identity field is None: without a user there is
    no policy to resolve.
    """
    configurable: AgentConfigurable = configurable_of(request)
    stream_id = configurable.get("stream_id")
    user_id = configurable.get("user_id")
    # Never ``thread_id`` — inside the executor or a subagent that is the
    # ``executor_<conv>`` wrapper, so the approval would be filed against a conversation
    # the client never asks about.
    conversation_id = configurable.get("conversation_id")
    if not stream_id or not user_id or not conversation_id:
        return None
    background = configurable.get("execution_mode") == "background"
    # Inherited unchanged from comms (see build_agent_config): inside the executor or a
    # subagent the local task is an agent-authored paraphrase, never the user's words.
    turns = _user_turns(configurable.get("user_messages"))
    conversation = _conversation_of(configurable.get("recent_conversation"))
    # Background owner for the resume driver: stamped on any approval this run
    # registers so the verdict can wake the right unit of work. Live runs leave
    # it unset — they resume through the executor inbox, never re-enqueueing.
    owner_run_type: BackgroundOwner | None = None
    owner_id: str | None = None
    if background:
        workflow_id = configurable.get("workflow_id") or ""
        todo_id = configurable.get("active_todo_id") or ""
        if workflow_id:
            owner_run_type, owner_id = "workflow", workflow_id
        elif todo_id:
            owner_run_type, owner_id = "todo", todo_id
    return GateContext(
        stream_id,
        user_id,
        conversation_id,
        turns,
        background,
        owner_run_type,
        owner_id,
        conversation=conversation,
    )


async def _own_addresses(
    user_id: str, integration: str | None, configurable: AgentConfigurable
) -> tuple[str, ...]:
    """Return the user's own addresses: their sign-in email and the integration's accounts.

    A call that copies one of them reaches the user, never a stranger, so they are known.
    """
    try:
        record = await get_account_record(user_id, integration) if integration else None
    except Exception as e:  # fewer known addresses only makes a call ask, never run
        log.warning(
            f"{LogTag.HIL} own accounts unreadable; none known",
            error=str(e),
            error_type=type(e).__name__,
        )
        record = None
    names = [
        name
        for account in (record.accounts if record else [])
        for name in (account.label, *account.identity.values())
    ]
    return tuple(name for name in (configurable.get("email"), *names) if name and "@" in name)


def _conversation_of(raw: object) -> tuple[ConversationLine, ...]:
    """Parse the inherited conversation; a malformed one reads as none, so nothing is shown."""
    try:
        return tuple(_CONVERSATION.validate_python(raw or []))
    except ValidationError:
        log.warning(f"{LogTag.HIL} malformed recent_conversation; judging without it")
        return ()


async def _judge(
    request: ToolCallRequest,
    context: GateContext,
    call: GatedCall,
    summary: str,
    sent: SentMail | None,
    guarded_by: HilGuardSource,
) -> IntentDecision:
    """Ask the intent judge whether the user's request authorizes this call."""
    history = await _auto_history(context.user_id, call.name)
    tool = await gated_tool_object(request, context.user_id, call.name)
    integration = _integration_of(tool, call.name)
    if integration is None and tool is None:
        log.warning(f"{LogTag.HIL} tool and integration unresolved; asking", tool_name=call.name)
        return IntentDecision(HilAskReason.TOOL_UNRESOLVED, _TOOL_UNRESOLVED_REASON)
    # A deny rule is a security input: unreadable, the gate fails closed rather than judging without it.
    configurable: AgentConfigurable = configurable_of(request)
    prefs = await get_hil_preferences(context.user_id)
    never_auto = (
        hil_call_key(call.name, mcp_tool_identity(tool), call.args) in prefs.never_auto_tools
    )
    try:
        instructions = await get_all_instructions(context.user_id)
    except Exception as e:  # a rule the user saved may cover this call: ask rather than guess
        log.warning(
            f"{LogTag.HIL} saved instructions unreadable; asking",
            tool_name=call.name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return IntentDecision(HilAskReason.INSTRUCTIONS_UNREADABLE, _INSTRUCTIONS_UNREADABLE_REASON)
    if sent is not None and sent.unread is not None:
        return IntentDecision(HilAskReason.MAIL_UNREADABLE, _MAIL_UNREADABLE_REASON)
    judged = _judged_call(call, tool, summary, sent)
    own = await _own_addresses(context.user_id, integration, configurable)
    judged = replace(judged, grounded_targets=(*judged.grounded_targets, *own))
    standing_rules = tuple(
        text
        for scope in (GLOBAL_INSTRUCTIONS_SCOPE, integration)
        if scope and (text := instructions.get(scope))
    )
    decision = await judge_intent(
        AutoContext(
            user_id=context.user_id,
            history=history,
            never_auto=never_auto,
            # Only a permission the user granted can let a call run; a task
            # one reaches only the runs of its own task.
            permissions=permissions_reaching(
                prefs.standing_permissions,
                tool_name=call.name,
                integration=integration,
                active_todo_id=configurable.get("active_todo_id"),
            ),
            standing_rules=standing_rules,
        ),
        user_messages=context.user_messages,
        judge=JevIntentJudge(),
        call=judged,
        # Prior actions and recent assistant words are provenance for arguments,
        # never authorization — only the user's turns authorize. Only what the user saw
        # may ground a pick from a list; this run's own messages are context alone.
        prior_calls=prior_tool_calls(request.state, call.id),
        assistant=AssistantTurns(
            shown=assistant_lines(context.conversation),
            run=tuple(recent_assistant_turns(request.state)),
            conversation=context.conversation,
        ),
    )
    if isinstance(decision.because, HilRunReason):
        # An auto-run call has no card and no ledger row; this is its only record.
        scores = decision.judged
        capture(
            UserId(context.user_id),
            HilDecisionSubmitted(
                decision=ApprovalOutcome.APPROVED,
                tool_name=call.name,
                via="auto",
                standing_scope=None
                if decision.standing_scope is None
                else _STANDING_SCOPE_EVENT[decision.standing_scope],
                ran_because=decision.because,
                guarded_by=guarded_by,
                integration=integration,
                judge_choice=scores.choice if scores else None,
                judge_confidence=scores.confidence if scores else None,
            ),
        )
    return decision


def _judged_call(
    call: GatedCall, tool: BaseTool | None, summary: str, sent: SentMail | None
) -> JudgedCall:
    """Build the call as the judge sees it: a draft send is the email its draft holds."""
    if sent is None or sent.draft is None:
        return JudgedCall(
            tool_name=call.name,
            # The REAL tool's description — for an execute-proxied call the
            # request carries the proxy's object, which would mislead the judge.
            description=tool_description(tool),
            args=dict(shown_args(call, sent)),
            summary=summary,
            grounded_targets=tuple(sent.original.parties) if sent and sent.original else (),
            tool_schema=tool_schema(tool),
            can_be_contained=can_be_contained(call.name, call.args, mcp_tool_identity(tool)),
            only_tells_them=only_tells_them(call.name, mcp_tool_identity(tool)),
        )
    return draft_send_call(call.name, sent.draft, summary)


async def _changes_an_app(user_id: str, call: GatedCall) -> bool:
    """Whether the call could write to, send from or change an app the user connected.

    A browser tool drives the user's signed-in web apps and its page actions never come
    back through this gate, so a restricted run refuses every one of them. An app's own
    tool (Composio or MCP) counts unless it is classified read-only; a name nothing
    resolves cannot run either, so it changes nothing.
    """
    if call.name in BROWSER_TOOLS:
        return True
    resolved = await resolve_tool(user_id, call.name)
    # Resolution canonicalizes aliases such as browser-open, so the name it reports is the check.
    if resolved is not None and resolved.name in BROWSER_TOOLS:
        return True
    return await writes_to_an_app(resolved)


def _integration_of(tool: BaseTool | None, tool_name: str) -> str | None:
    """Return the integration whose saved instructions reach this call.

    An unresolved tool still names its Composio toolkit in its slug; an MCP tool
    that did not resolve has no slug, so None there means the gate cannot tell.
    """
    if tool is not None:
        return tool_integration_id(tool)
    integration = get_integration_by_tool_slug(tool_name)
    return integration.id if integration else None


async def _auto_history(user_id: str, tool_name: str) -> AutoHistory:
    """Build the judge's memory, or blank when the store cannot produce it.

    A history failure must degrade to "no signal", never to an exception out
    of the gate (which fails closed into a deny) and never to authorization.
    """
    try:
        rows = await approval_ledger_repository.recent_tool_outcomes(user_id, tool_name)
    except Exception as e:
        log.warning(
            f"{LogTag.HIL} auto history unavailable; judging without memory",
            tool_name=tool_name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return AutoHistory()
    return summarize_history(rows)


# --- what a blocked call tells the model (text lives in prompts.py) ---------------------


@dataclass(frozen=True)
class _AutoVerdict:
    """The gate's conclusion before the ledger: run the call (no why), or ask with a model-facing note."""

    why: WhyAsked | None
    note: str = ""


async def _auto_ledger_verdict(
    request: ToolCallRequest,
    context: GateContext,
    call: GatedCall,
    policy: PolicyAsk | PolicyAuto,
    sent: SentMail | None,
) -> _AutoVerdict:
    """Let auto mode run a ledger-path call, or say why it still needs the user.

    Never a connector call: the policy decides those itself and never returns auto.
    """
    if isinstance(policy, PolicyAsk):
        return _AutoVerdict(WhyAsked(policy.asked_because, policy.guarded_by))
    integration_name = await _integration_name_for(request, context.user_id, call.name)
    summary = describe_call(
        call.name,
        shown_args(call, sent),
        integration_name,
        call.account,
        clock=run_clock(configurable_of(request)),
    ).headline
    decision = await _judge(request, context, call, summary, sent, policy.guarded_by)
    because = decision.because
    if isinstance(because, HilRunReason):
        log.info(
            f"{LogTag.HIL} auto-approved (ledger path)",
            call_name=call.name,
            reason=decision.reason,
        )
        return _AutoVerdict(None)
    note = f" Auto mode wasn't sure: {decision.reason}" if decision.reason else ""
    return _AutoVerdict(WhyAsked(because, policy.guarded_by, decision.judged), note)


def _live_envelope_message(
    call: GatedCall, context: GateContext, live: ApprovalLedgerDocument
) -> ToolMessage:
    """Point the model at the live envelope this call collapsed into."""
    if live.outcome is ApprovalOutcome.APPROVED:
        return _tool_message(
            call,
            f"APPROVED {live.approval_id}: {live.summary} already approved, "
            "awaiting redeem — not awaiting the user's decision. Do not "
            "re-request it; redeem it or continue other work.",
            "pending",
        )
    return _tool_message(
        call,
        f"PENDING {live.approval_id}: {live.summary} already requested and "
        f"awaiting the user's decision. "
        f"{_pending_guidance(live.approval_id, background=context.background)}",
        "pending",
    )


def _same_run_refusal_message(call: GatedCall, denied: ApprovalLedgerDocument) -> ToolMessage:
    """Refuse a re-issue of a call the user already denied inside this run."""
    denied_why = f" The user said: {denied.feedback!r}." if denied.feedback else ""
    return _tool_message(
        call,
        f"REFUSED {denied.approval_id}: the user denied {denied.summary} "
        f"in this run.{denied_why} "
        "DO NOT re-request it. State what you skipped and continue without it.",
        "denied",
    )


def prior_denial_note(prior: ApprovalLedgerDocument | None) -> str:
    """Render the earlier-denial aside for a fresh ask; empty when the same call was never denied."""
    if prior is None or prior.outcome is not ApprovalOutcome.DENIED:
        return ""
    denied = prior
    when = f" at {denied.decided_at.isoformat()}" if denied.decided_at else ""
    why = f", saying {denied.feedback!r}" if denied.feedback else ""
    return (
        f" The user denied this exact call{when}{why}. Only re-ask if "
        "something changed or the user asked for it."
    )


def _gate_error_message(call: GatedCall) -> ToolMessage:
    """Tell the model the gate itself failed — the user was never asked."""
    return _tool_message(call, GATE_ERROR_TEMPLATE.format(tool=call.name), "error")


async def _invalid_args_message(
    request: ToolCallRequest, user_id: str, call: GatedCall
) -> ToolMessage | None:
    """Fail fast on malformed args before any card exists.

    The user must never approve a call the model will have to retry: validate
    against the exact schema execution uses (dispatch._validate_args) and answer
    with the schema error instead of registering. Unresolvable and schemaless
    tools skip — execution validates authoritatively.
    """
    try:
        tool = await gated_tool_object(request, user_id, call.name)
    except Exception as e:
        log.warning(
            f"{LogTag.HIL} Pre-validation tool resolve failed; skipping arg check",
            tool=call.name,
            error_type=type(e).__name__,
        )
        return None
    if tool is None:
        return None
    validated = _validate_args(tool, call.args)
    if isinstance(validated, DispatchError):
        return _tool_message(
            call,
            f"Invalid arguments for {call.name}: {validated.detail} "
            f"No approval was requested. {validated.hint}",
            "error",
        )
    return None


class ApprovalDestination(StrEnum):
    """Where a pending approval surfaces for the user, independent of its prose."""

    CHAT = "chat"
    CONVERSATION = "conversation"


_DESTINATION_WORDING: dict[ApprovalDestination, str] = {
    ApprovalDestination.CHAT: "their chat when this run ends",
    ApprovalDestination.CONVERSATION: (
        "this conversation, which shows in their chat list while it waits "
        "(this run has no watcher; nothing here will wake it)"
    ),
}


def _approval_destination(*, background: bool) -> ApprovalDestination:
    """Return the destination contract a pending approval is rendered from."""
    return ApprovalDestination.CONVERSATION if background else ApprovalDestination.CHAT


def _pending_guidance(approval_id: str, *, background: bool = False) -> str:
    """Describe what the model can and cannot do about a pending approval.

    Shared by the fresh-register and live-dedup branches so the two never
    drift: the approval's lifecycle is identical whichever branch produced it.
    Background runs get the park wording: nobody is watching this stream, so
    the card waits in its conversation and durable work resumes off it.
    """
    where = _DESTINATION_WORDING[_approval_destination(background=background)]
    return (
        f"The approval request appears to the user in {where}, and they decide there; "
        "you cannot approve it yourself. "
        f'If this step is not needed, withdraw it with execute(tool_name="revoke", '
        f'data={{"id": "{approval_id}"}}) before the run ends and the user will never see it. '
        "If it is genuinely needed, leave it and move on to independent work "
        "or exit — you will be woken with the approval and run it via "
        'execute(tool_name="approve", data={"id": ...}). '
        "Re-calling with the same arguments returns the same pending id: it "
        "never runs the tool directly — after approval you run it once via "
        "the approve ticket."
    )


def _tool_message(call: GatedCall, content: str, status: HILToolMessageStatus) -> ToolMessage:
    return ToolMessage(
        content=content,
        tool_call_id=call.id,
        name=call.name,
        additional_kwargs={HIL_STATUS_KWARG: status},
    )


def run_clock(configurable: AgentConfigurable) -> UserClock:
    """Return the run's home clock, so a description says "tomorrow" on the user's calendar."""
    return UserClock.current(Timezone.parse_strict(configurable.get("user_timezone")))


async def _integration_name_for(
    request: ToolCallRequest, user_id: str, tool_name: str
) -> str | None:
    """Name the approval card's integration, reading the real tool behind a proxied call."""
    return await integration_name_of(
        tool_name, lambda: gated_tool_object(request, user_id, tool_name)
    )


# --- asking on the ledger: shared with an outside app's calls (connected_app.py) ---------


@dataclass(frozen=True)
class Ask:
    """One gated call to ask the user about, as its card and its ledger row will hold it."""

    proposal: ApprovalProposal
    #: The logged live work the approval holds; the ledger row takes it from here.
    task_id: str
    call: GatedCall
    description: ApprovalDescription
    integration_name: str | None
    #: The run that asks; a background one has no live client, so its card is pushed at once.
    stream_id: str
    background: bool
    why: WhyAsked
    #: The integration id the call acts in; None when the gate could not resolve one.
    integration_id: str | None
    connector: ConnectorCall | None = None


async def ask_on_ledger(ask: Ask) -> str | ApprovalLedgerDocument:
    """Ask in the log first, then register the row: a row exists only for a request the log holds.

    Return the new approval's id, or the live row a concurrent identical ask registered first.
    A request whose row never landed is one the sweeper withdraws.
    """
    proposal = ask.proposal
    ap_id = new_approval_id()
    await record_approval_requested(
        proposal.conversation_id,
        proposal.user_id,
        ApprovalRequested(
            id=f"approval:{ap_id}",
            task_id=ask.task_id,
            approval_id=ap_id,
            description=ask.description,
            expires_at=datetime.now(UTC) + timedelta(seconds=HIL_APPROVAL_TIMEOUT_SECONDS),
            tool_call_id=ask.call.id,
            gated_tool_name=ask.call.name,
            integration_name=ask.integration_name,
            args_preview=to_jsonable_python(  # NOSONAR python:S8966
                readable_args(ask.call.name, ask.call.args)
            ),
            # Only a check the card can explain in plain words shows a line; a policy ask shows none.
            auto_reason=ASK_SENTENCES.get(ask.why.asked_because),
            always_asks=asks_every_time(ask.call.name, ask.call.args, ask.connector),
        ),
    )
    registered = await approval_ledger_repository.register(
        proposal.model_copy(update={"task_id": ask.task_id}), ap_id
    )
    if registered != ap_id:
        await record_approval_decided(
            proposal.conversation_id, proposal.user_id, ap_id, ApprovalOutcome.WITHDRAWN, None
        )
        winner = await approval_ledger_repository.get_by_approval_id(registered)
        if winner is None:
            raise ApprovalRequestNotFoundError()
        return winner
    log.info(
        f"{LogTag.HIL} Ledger registered gated call", approval_id=ap_id, tool_name=ask.call.name
    )
    announce_approval(
        GatedApproval(
            approval_id=ap_id,
            stream_id=ask.stream_id,
            user_id=proposal.user_id,
            conversation_id=proposal.conversation_id,
            tool_call=ask.call,
            summary=ask.description.headline,
            description=ask.description,
            integration_name=ask.integration_name,
            why=ask.why,
            integration_id=ask.integration_id,
        ),
        background=ask.background,
    )
    return ap_id


#: The ended asks of a call that may still refuse it: GAIA's own runs hear only a no.
_DENIED_ONLY: frozenset[ApprovalOutcome] = frozenset({ApprovalOutcome.DENIED})


@dataclass(frozen=True)
class LedgerCall:
    """One gated call as the ledger dedupes and asks it: whose, in which chat, proposed by whom."""

    user_id: str
    conversation_id: str
    call: GatedCall
    #: The draft a draft send would send, read once by the caller.
    sent: SentMail | None
    #: The real tool behind the call, looked up only when the ask needs it.
    tool: Callable[[], Awaitable[BaseTool | None]]
    clock: UserClock
    owner_agent: str
    #: The run that asks: the stream its card goes to, and the run the ask names as its proposer.
    stream_id: str
    background: bool
    why: WhyAsked
    owner_run_type: LedgerOwner | None = None
    owner_id: str | None = None
    #: What the user typed to answer a background run, kept for the run an approval resumes.
    answered: TypedAnswer | None = None
    #: The outside app's grant the call comes through: its asks are its own (see approval_fingerprint).
    grant: str | None = None
    #: Which ended asks of the same call the caller may still refuse it with.
    refused_outcomes: frozenset[ApprovalOutcome] = _DENIED_ONLY
    #: A connector call: its card reads as its spec says and its rule keys by command type.
    connector: ConnectorCall | None = None


@dataclass(frozen=True)
class Collapsed:
    """A live ask of the same call answers it: still waiting, or approved and not yet run."""

    row: ApprovalLedgerDocument


@dataclass(frozen=True)
class Refused:
    """The newest ended ask of the same call that the caller says still refuses it."""

    row: ApprovalLedgerDocument


@dataclass(frozen=True)
class Twinned:
    """The call was asked, but a concurrent identical ask registered first: that live row answers it."""

    row: ApprovalLedgerDocument


@dataclass(frozen=True)
class Asked:
    """The call was asked afresh under its new approval."""

    approval_id: str
    summary: str
    #: The newest ended ask of the same call that no longer refuses it; None when there is none.
    prior: ApprovalLedgerDocument | None


LedgerAnswer = Collapsed | Refused | Twinned | Asked


async def ask_once(
    ledger_call: LedgerCall,
    *,
    refuses: Callable[[ApprovalLedgerDocument], bool],
    work: Callable[[str], Awaitable[str]],
) -> LedgerAnswer:
    """Answer a gated call from the ledger, or ask the user about it: the one dedupe every asker uses.

    A live ask of the same call answers it; the newest ended one answers when refuses says so.
    Otherwise work(headline) names the logged work the ask holds, and the call is asked.
    """
    call, conversation_id = ledger_call.call, ledger_call.conversation_id
    sent = ledger_call.sent
    approved_draft_digest = (
        draft_digest(sent.draft) if sent is not None and sent.draft is not None else None
    )
    fingerprint = approval_fingerprint(
        call.name,
        call.args,
        call.account,
        draft_hash=approved_draft_digest,
        grant=ledger_call.grant,
    )
    live = await approval_ledger_repository.find_live(fingerprint, conversation_id)
    if live is not None:
        return Collapsed(live)
    ended = await approval_ledger_repository.find_latest_ended(
        fingerprint, conversation_id, ledger_call.refused_outcomes
    )
    if ended is not None and refuses(ended):
        return Refused(ended)
    connector = ledger_call.connector
    integration_name = (
        connector.connector_name
        if connector is not None
        else await integration_name_of(call.name, ledger_call.tool)
    )
    amended = (
        await approval_ledger_repository.find_amended(call.amends, conversation_id)
        if call.amends
        else None
    )
    # A draft send's earlier ask held only the draft's id, so no change can be read off it.
    amended_args = None
    if amended is not None and amended.tool_name == call.name and call.name not in DRAFT_SEND_APPS:
        # The change may name another message or account, so the earlier call's mail is its own.
        earlier = replace(call, args=amended.args, account=amended.account)
        amended_args = shown_args(earlier, await read_sent_mail(ledger_call.user_id, earlier))
    description = (
        describe_connector_call(connector.plan, connector.connector_name)
        if connector is not None
        else describe_call(
            call.name,
            shown_args(call, sent),
            integration_name,
            call.account,
            amended_args=amended_args,
            clock=ledger_call.clock,
        )
    )
    task_id = await work(description.headline)
    tool = None if connector is not None else await ledger_call.tool()
    asked = await ask_on_ledger(
        Ask(
            proposal=ApprovalProposal(
                conversation_id=conversation_id,
                user_id=ledger_call.user_id,
                fingerprint=fingerprint,
                tool_name=call.name,
                tool_key=(
                    connector.key
                    if connector is not None
                    else hil_call_key(call.name, mcp_tool_identity(tool), call.args)
                ),
                args=call.args,
                account=call.account,
                summary=description.headline,
                preview=call_preview(readable_args(call.name, call.args)),
                about=integration_name,
                owner_agent=ledger_call.owner_agent,
                proposing_run_id=ledger_call.stream_id,
                owner_run_type=ledger_call.owner_run_type,
                owner_id=ledger_call.owner_id,
                answered=ledger_call.answered,
                approved_draft_digest=approved_draft_digest,
            ),
            task_id=task_id,
            call=call,
            description=description,
            integration_name=integration_name,
            stream_id=ledger_call.stream_id,
            background=ledger_call.background,
            why=ledger_call.why,
            integration_id=None if connector is not None else _integration_of(tool, call.name),
            connector=connector,
        )
    )
    if isinstance(asked, ApprovalLedgerDocument):
        return Twinned(asked)
    return Asked(asked, description.headline, ended)


def call_preview(args: dict[str, object]) -> str:
    """Return a ledger row's short preview of the call's arguments."""
    return clip_text(json.dumps(args, default=str), _PREVIEW_CHARS)


async def integration_name_of(
    tool_name: str, tool: Callable[[], Awaitable[BaseTool | None]]
) -> str | None:
    """Name the approval card's integration: the registry category, else the MCP server."""
    registry = await get_tool_registry()
    category = registry.get_category(registry.get_category_of_tool(tool_name))
    if category is not None:
        return category.integration_name
    mcp_tool = mcp_tool_identity(await tool())
    if mcp_tool is None:
        return None
    resolved = await IntegrationResolver.resolve(mcp_tool.integration_id)
    return resolved.name if resolved else mcp_tool.integration_id
