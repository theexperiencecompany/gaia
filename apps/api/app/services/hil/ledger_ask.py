"""Ask the user about a gated call on the approval ledger, once: the layer every asker shares.

ask_once dedupes a call against its live and ended asks, then logs the request and registers
its ledger row (ask_on_ledger). The gate (gate.py) and an outside app's calls (connected_app.py)
both ask through it, so a card, its row and its dedupe never differ between them.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
import json

from langchain_core.tools import BaseTool
from pydantic_core import to_jsonable_python

from app.agents.tools.core.registry import get_tool_registry
from app.agents.tools.tool_integration import tool_integration_id
from app.config.oauth_config import get_integration_by_tool_slug
from app.constants.hil import ASK_SENTENCES, HIL_APPROVAL_TIMEOUT_SECONDS, LedgerOwner
from app.constants.log_tags import LogTag
from app.db.repositories.approval_ledger import approval_ledger_repository, new_approval_id
from app.models.conversation_log_models import ApprovalRequested
from app.models.hil_models import (
    ApprovalDescription,
    ApprovalLedgerDocument,
    ApprovalProposal,
)
from app.models.typed_answer import TypedAnswer
from app.services.conversation.work_log import record_approval_decided, record_approval_requested
from app.services.hil.bridge import announce_approval
from app.services.hil.connector_describe import describe_connector_call
from app.services.hil.connector_risk import ConnectorCall
from app.services.hil.describe import describe_call, readable_args
from app.services.hil.draft_send import (
    DRAFT_SEND_APPS,
    SentMail,
    draft_digest,
    read_sent_mail,
    shown_args,
)
from app.services.hil.errors import ApprovalRequestNotFoundError
from app.services.hil.fingerprint import approval_fingerprint
from app.services.hil.policy import asks_every_time
from app.services.hil.tool_key import hil_call_key, mcp_tool_identity
from app.services.hil.utils import GatedApproval, GatedCall, WhyAsked
from app.services.hil.when import UserClock
from app.services.integrations.integration_resolver import IntegrationResolver
from app.utils.general_utils import clip_text
from shared.py.approvals import ApprovalOutcome
from shared.py.wide_events import log

_PREVIEW_CHARS = 500


def integration_of(tool: BaseTool | None, tool_name: str) -> str | None:
    """Return the integration whose saved instructions reach this call.

    An unresolved tool still names its Composio toolkit in its slug; an MCP tool
    that did not resolve has no slug, so None there means the gate cannot tell.
    """
    if tool is not None:
        return tool_integration_id(tool)
    integration = get_integration_by_tool_slug(tool_name)
    return integration.id if integration else None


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
            auto_reason=ASK_SENTENCES[ask.why.asked_because],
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
            integration_id=None if connector is not None else integration_of(tool, call.name),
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
