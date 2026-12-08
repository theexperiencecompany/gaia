"""Ask the user in GAIA before an outside app's call that needs approval, and run it once they approve.

An outside app has no GAIA conversation, so its asks land in the user's Connected apps
chat, each as detached work parked on its approval: the same card, ledger row and push
as every other ask (gate.ask_on_ledger). The app is answered pending, with a link to that
chat. It calls again with the same arguments, and the newest ask of that call answers:
still pending, approved (run now, once, through the approve ticket's redeem), or declined
or expired (refused for CONNECTED_APP_REFUSAL_WINDOW after). A call whose ask was
withdrawn, or whose approved run already happened, asks afresh.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from app.agents.tools.execute.dispatch import ToolExecutionResult
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.hil import (
    CONNECTED_APP_OWNER,
    CONNECTED_APP_REFUSAL_WINDOW,
    CONNECTED_APPS_CONVERSATION_TITLE,
    HIL_APPROVAL_TIMEOUT_SECONDS,
)
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.chat_models import SystemPurpose
from app.models.conversation_log_models import Notice, WorkOutcome
from app.models.execute_models import (
    ApprovalLink,
    ConnectedApp,
    DispatchError,
    DispatchErrorKind,
)
from app.models.hil_models import ApprovalLedgerDocument, ApprovalProposal
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.work_log import (
    WorkReport,
    logged_decision,
    record_work_carried,
    record_work_finished,
)
from app.services.conversation_service import get_or_create_system_conversation
from app.services.hil.describe import describe_call
from app.services.hil.draft_send import draft_digest, read_sent_draft, shown_args
from app.services.hil.fingerprint import approval_fingerprint
from app.services.hil.gate import Ask, ask_on_ledger, call_preview, integration_name_of
from app.services.hil.ledger_decide import redeem_approved
from app.services.hil.policy import call_policy
from app.services.hil.tool_key import hil_call_key, mcp_tool_identity
from app.services.hil.utils import GatedCall
from app.services.hil.when import UserClock
from app.utils.artifact_utils import FILE_LINKS
from app.utils.timezone import Timezone
from shared.py.approvals import ApprovalOutcome


@dataclass(frozen=True)
class AppCall:
    """One outside app's call as dispatch admitted it: validated arguments, the account it names."""

    user_id: str
    app: ConnectedApp
    resolved: ResolvedTool
    args: dict[str, object]
    account: str | None
    config: RunnableConfig


@dataclass(frozen=True)
class AppPending:
    """The call waits on the user's approval: where they decide it, and what the app is told."""

    link: ApprovalLink
    error: DispatchError


#: What an outside app's gated call comes to: it waits, it is refused, or it ran once approved.
AppVerdict = AppPending | DispatchError | ToolExecutionResult


async def app_call_verdict(call: AppCall) -> AppVerdict | None:
    """Answer an outside app's call by the user's approval policy; None when it may run now."""
    name = call.resolved.name

    async def tool() -> BaseTool:
        return call.resolved.tool

    if await call_policy(call.user_id, name, call.args, tool) == "allow":
        return None
    gated = GatedCall(name=name, id="", args=call.args, account=call.account)
    sent = await read_sent_draft(call.user_id, gated)
    digest = draft_digest(sent.draft) if sent is not None and sent.draft is not None else None
    conversation_id = await get_or_create_system_conversation(
        call.user_id, CONNECTED_APPS_CONVERSATION_TITLE, SystemPurpose.CONNECTED_APPS
    )
    fingerprint = approval_fingerprint(
        name, call.args, call.account, draft_hash=digest, grant=call.app.grant_id
    )
    latest = await approval_ledger_repository.find_latest(fingerprint, conversation_id)
    if latest is not None and (answer := await _answer_from(latest, call)) is not None:
        return answer

    integration_name = await integration_name_of(name, tool)
    description = describe_call(
        name,
        shown_args(gated, sent),
        integration_name,
        call.account,
        clock=_user_clock(call.config),
    )
    task_id = str(uuid4())
    await _start_ask(call, conversation_id, task_id, description.headline)
    asked = await ask_on_ledger(
        Ask(
            proposal=ApprovalProposal(
                conversation_id=conversation_id,
                user_id=call.user_id,
                fingerprint=fingerprint,
                tool_name=name,
                tool_key=hil_call_key(name, mcp_tool_identity(call.resolved.tool), call.args),
                args=call.args,
                account=call.account,
                summary=description.headline,
                preview=call_preview(call.args),
                owner_agent=call.app.grant_id,
                proposing_run_id=task_id,
                owner_run_type=CONNECTED_APP_OWNER,
                owner_id=call.app.grant_id,
                approved_draft_digest=digest,
            ),
            task_id=task_id,
            call=GatedCall(name=name, id=task_id, args=call.args, account=call.account),
            description=description,
            integration_name=integration_name,
            stream_id=task_id,
            background=True,
        )
    )
    # Parked on its approval: the decision ends it, and nothing in GAIA carries it on.
    await record_work_finished(
        conversation_id,
        call.user_id,
        task_id,
        WorkOutcome.DONE,
        WorkReport(text="", nothing_for_user=True),
    )
    if isinstance(asked, ApprovalLedgerDocument):
        return await _answer_from(asked, call) or _pending(asked, name)
    return _pending_of(asked, description.headline, conversation_id, name)


async def _start_ask(call: AppCall, conversation_id: str, task_id: str, headline: str) -> None:
    """Say in the chat which app asks, and start the detached work its approval belongs to."""
    await accept(
        runtime_ports(),
        conversation_id,
        call.user_id,
        Notice(
            id=f"app-ask:{task_id}",
            text=f"{call.app.name} wants to do this through your GAIA: {headline}",
            origin=f"connected app {call.app.name} (grant {call.app.grant_id})",
        ),
    )
    if not await record_work_carried(conversation_id, call.user_id, task_id, detached=True):
        raise RuntimeError(f"the Connected apps chat refused the ask of {call.app.grant_id}")


async def _answer_from(row: ApprovalLedgerDocument, call: AppCall) -> AppVerdict | None:
    """Answer the call from its newest ask; None when that ask no longer answers it."""
    name = call.resolved.name
    decided = await logged_decision(row.conversation_id, row.user_id, row.approval_id)
    if decided is None:
        return _pending(row, name)
    match decided.outcome:
        case ApprovalOutcome.APPROVED if decided.action is not None:
            return None
        case ApprovalOutcome.APPROVED if decided.feedback:
            return DispatchError(
                kind=DispatchErrorKind.APPROVAL_NOT_RUN,
                detail=(
                    f"The user approved '{name}' with a change in GAIA: {decided.feedback!r}. "
                    "Nothing was run."
                ),
                hint="Make that change and call again; the changed call asks the user afresh.",
            )
        case ApprovalOutcome.APPROVED:
            return await _redeem(row, call)
        case ApprovalOutcome.DENIED | ApprovalOutcome.EXPIRED if _still_answers(row):
            return _refusal(row, name, decided.outcome, decided.feedback)
    return None


async def _redeem(row: ApprovalLedgerDocument, call: AppCall) -> AppVerdict:
    """Run the approved call once, as the user approved it; a second redeem is refused."""
    redeemed = await redeem_approved(
        row.approval_id,
        user_id=row.user_id,
        conversation_id=row.conversation_id,
        caller=call.app.grant_id,
        run_config=call.config,
    )
    if redeemed.result is not None:
        return redeemed.result
    return DispatchError(
        kind=DispatchErrorKind.APPROVAL_NOT_RUN,
        detail=f"The user approved '{row.tool_name}', but it was not run: {redeemed.detail}",
        hint="Tell the user what happened instead of retrying.",
    )


def _ended_at(row: ApprovalLedgerDocument) -> datetime:
    """Return when a declined or expired ask ended: its decision, else its lapse."""
    if row.decided_at is not None:
        return row.decided_at
    if row.created_at is None:
        raise ValueError(f"approval {row.approval_id} has no created_at, so its lapse is unknown")
    return row.created_at + timedelta(seconds=HIL_APPROVAL_TIMEOUT_SECONDS)


def _still_answers(row: ApprovalLedgerDocument) -> bool:
    return datetime.now(UTC) < _ended_at(row) + CONNECTED_APP_REFUSAL_WINDOW


def _refusal(
    row: ApprovalLedgerDocument, name: str, outcome: ApprovalOutcome, feedback: str | None
) -> DispatchError:
    asks_again = (_ended_at(row) + CONNECTED_APP_REFUSAL_WINDOW).strftime("%Y-%m-%d %H:%M UTC")
    if outcome is ApprovalOutcome.DENIED:
        said = f" They said: {feedback!r}." if feedback else ""
        return DispatchError(
            kind=DispatchErrorKind.APPROVAL_DENIED,
            detail=f"The user declined '{name}' in GAIA ({row.summary}).{said}",
            hint=(
                "Nothing was run. Do not call it again; tell the user it was declined. "
                f"The same call asks them again after {asks_again}."
            ),
        )
    return DispatchError(
        kind=DispatchErrorKind.APPROVAL_EXPIRED,
        detail=f"Nobody approved '{name}' in GAIA before its request lapsed ({row.summary}).",
        hint=(
            "Nothing was run. Ask the user whether they still want it; "
            f"the same call asks them again after {asks_again}."
        ),
    )


def _pending(row: ApprovalLedgerDocument, name: str) -> AppPending:
    return _pending_of(row.approval_id, row.summary, row.conversation_id, name)


def approval_link(approval_id: str, conversation_id: str) -> ApprovalLink:
    """Return where the user decides an approval an outside app waits on: its conversation in GAIA."""
    return ApprovalLink(approval_id=approval_id, url=FILE_LINKS.conversation_page(conversation_id))


def _pending_of(approval_id: str, summary: str, conversation_id: str, name: str) -> AppPending:
    link = approval_link(approval_id, conversation_id)
    url = link.url
    return AppPending(
        link=link,
        error=DispatchError(
            kind=DispatchErrorKind.APPROVAL_PENDING,
            detail=f"'{name}' needs the user's approval in GAIA before it runs: {summary}.",
            hint=(
                f"Nothing was run yet. Ask the user to approve it at {url}, then call again "
                "with the same arguments. Calling again before they decide returns this "
                f"same request ({approval_id})."
            ),
        ),
    )


def _user_clock(config: RunnableConfig) -> UserClock:
    """Return the user's home clock, so a description says "tomorrow" on their calendar."""
    configurable: AgentConfigurable = agent_configurable(config)
    return UserClock.current(Timezone.parse(configurable.get("user_timezone")))
