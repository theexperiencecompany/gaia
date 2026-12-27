"""Ask the user in GAIA before an outside app's call that needs approval, and run it once they approve.

An outside app has no GAIA conversation, so its asks land in the user's Connected apps
chat, each as detached work parked on its approval: the same dedupe, card, ledger row and
push as every other ask (gate.ask_once). The app is answered pending, with a link to that
chat. It calls again with the same arguments, and the ask of that call answers: still
pending, approved (run now, once, through the approve ticket's redeem), or declined or
expired (refused for CONNECTED_APP_REFUSAL_WINDOW after). A call whose ask was withdrawn,
or whose approved run already happened, asks afresh.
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
    CONNECTED_APPS_CHAT_OPENING,
    CONNECTED_APPS_CONVERSATION_TITLE,
    HIL_APPROVAL_TIMEOUT_SECONDS,
)
from app.db.repositories.conversations import conversation_repository
from app.models.agent_models import agent_configurable
from app.models.chat_models import SystemPurpose
from app.models.conversation_log_models import Notice, WorkOutcome
from app.models.execute_models import (
    ApprovalLink,
    ConnectedApp,
    DispatchError,
    DispatchErrorKind,
)
from app.models.hil_models import ApprovalLedgerDocument
from app.services.conversation.log import accept
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.work_log import (
    WorkReport,
    logged_decision,
    record_work_carried,
    record_work_finished,
)
from app.services.conversation_service import SystemChat, log_in_system_conversation
from app.services.hil.call_files import MailNotReadError
from app.services.hil.draft_send import read_sent_draft
from app.services.hil.gate import (
    Collapsed,
    LedgerCall,
    Refused,
    Twinned,
    ask_once,
    prior_denial_note,
    run_clock,
)
from app.services.hil.ledger_decide import redeem_approved
from app.services.hil.policy import call_policy
from app.services.hil.prompts import MAIL_NOT_READ, MAIL_NOT_READ_HINT
from app.services.hil.utils import GatedCall
from app.utils.artifact_utils import FILE_LINKS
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
    """Answer an outside app's call by the user's approval policy; None when it may run now.

    Auto mode has no request of the user's to judge an app's call against, so it asks.
    """
    name = call.resolved.name

    async def tool() -> BaseTool:
        return call.resolved.tool

    if await call_policy(call.user_id, name, call.args, tool) == "allow":
        return None
    task_id = str(uuid4())
    gated = GatedCall(name=name, id=task_id, args=call.args, account=call.account)
    conversation_id = await connected_apps_chat(call.user_id)

    async def start(headline: str) -> str:
        await _start_ask(call, conversation_id, task_id, headline)
        return task_id

    try:
        answer = await ask_once(
            LedgerCall(
                user_id=call.user_id,
                conversation_id=conversation_id,
                call=gated,
                sent=await read_sent_draft(call.user_id, gated),
                tool=tool,
                clock=run_clock(agent_configurable(call.config)),
                owner_agent=call.app.grant_id,
                stream_id=task_id,
                background=True,
                owner_run_type=CONNECTED_APP_OWNER,
                owner_id=call.app.grant_id,
                grant=call.app.grant_id,
                refused_outcomes=_REFUSING_OUTCOMES,
            ),
            refuses=_still_answers,
            work=start,
        )
    except MailNotReadError as unread:
        return DispatchError(
            kind=DispatchErrorKind.INVALID_ARGS,
            detail=MAIL_NOT_READ.format(tool=name, reason=unread),
            hint=MAIL_NOT_READ_HINT,
        )
    if isinstance(answer, Collapsed | Refused):
        return await _answer_from(answer.row, call) or _pending(answer.row, name)
    # Parked on its approval: the decision ends it, and nothing in GAIA carries it on.
    await record_work_finished(
        conversation_id,
        call.user_id,
        task_id,
        WorkOutcome.DONE,
        WorkReport(text="", nothing_for_user=True),
    )
    if isinstance(answer, Twinned):
        return await _answer_from(answer.row, call) or _pending(answer.row, name)
    return _pending_of(
        answer.approval_id,
        answer.summary,
        conversation_id,
        name,
        prior=prior_denial_note(answer.prior),
    )


async def connected_apps_chat(user_id: str) -> str:
    """Return the user's Connected apps chat, opening it with a note on what it is for."""
    existing = await conversation_repository.find_system_conversation(
        user_id, SystemPurpose.CONNECTED_APPS
    )
    if existing is not None:
        return existing.conversation_id
    chat = SystemChat(
        user_id, CONNECTED_APPS_CONVERSATION_TITLE, SystemPurpose.CONNECTED_APPS, None
    )
    opened = await log_in_system_conversation(
        runtime_ports(),
        chat,
        Notice(
            id=f"connected-apps-opened:{user_id}",
            text=CONNECTED_APPS_CHAT_OPENING,
            origin="connected apps",
        ),
    )
    return opened.conversation_id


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
        case (
            ApprovalOutcome.DENIED
            | ApprovalOutcome.EXPIRED
            | ApprovalOutcome.CANCELLED
            | ApprovalOutcome.WITHDRAWN
        ):
            pass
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


#: An app hears its declined or lapsed ask for CONNECTED_APP_REFUSAL_WINDOW after it ended.
_REFUSING_OUTCOMES = frozenset({ApprovalOutcome.DENIED, ApprovalOutcome.EXPIRED})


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


def _pending_of(
    approval_id: str, summary: str, conversation_id: str, name: str, *, prior: str = ""
) -> AppPending:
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
                f"same request ({approval_id}).{prior}"
            ),
        ),
    )
