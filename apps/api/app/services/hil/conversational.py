"""Resolve pending HIL approvals from a bot user's next chat reply; web uses the decision endpoint.

A reply approves (a change rides as feedback), denies, or is a new request that runs while
the approvals stay pending. A reply in the prompt's grammar ("yes", "no", "yes 1 and 3")
decides with no model (reply_grammar.py); anything else goes to JEV, and a classifier error
leaves everything pending. A separate-turn consent never reaches JEV: only a plain reply as
the very next message, inside CONSENT_REPLY_WINDOW and naming it when several wait, answers
it, and any other message lapses it, so a forwarded or pasted "stop asking" never consents.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import assert_never

from app.constants.hil import (
    CONSENT_LAPSED_FEEDBACK,
    CONSENT_REPLY_WINDOW,
    HIL_CLASSIFIER_HISTORY_TURNS,
    SEPARATE_TURN_CONSENT_TOOLS,
    ApprovalDecision,
    ReplyChoice,
)
from app.constants.log_tags import LogTag
from app.models.hil_models import (
    ApprovalLedgerDocument,
    BatchDecisionResult,
    BatchItemDecision,
    DecisionAction,
    DecisionResult,
)
from app.models.message_models import MessageDict
from app.services.hil.bridge import build_action_detail
from app.services.hil.jev_reply import ask_jev_reply, settle_reply
from app.services.hil.ledger_decide import decide_ledger
from app.services.hil.pending import PendingApproval, pending_approvals
from app.services.hil.reply_grammar import PlainReply, read_plain_reply
from shared.py.approvals import ActionResult, ApprovalOutcome
from shared.py.wide_events import log

# Ground truth for a settled ledger row in the bot reply's words: the action's
# result when one ran, else how the approval ended.
LEDGER_OUTCOME_TEXT: dict[ApprovalOutcome, str] = {
    ApprovalOutcome.APPROVED: "approved by the user; the agent runs it from the ticket",
    ApprovalOutcome.DENIED: "denied by the user; the action did NOT run",
    ApprovalOutcome.EXPIRED: "expired unanswered; the action did NOT run",
    ApprovalOutcome.CANCELLED: "cancelled when the user stopped the work; the action did NOT run",
    ApprovalOutcome.WITHDRAWN: "withdrawn by the agent; the action did NOT run",
}
LEDGER_ACTION_TEXT: dict[ActionResult, str] = {
    ActionResult.EXECUTING: "approved by the user and running now",
    ActionResult.EXECUTED: "approved by the user and executed",
    ActionResult.FAILED: "approved by the user but execution failed",
    ActionResult.UNKNOWN: "approved by the user but the outcome is unknown; never retried",
}


@dataclass(frozen=True)
class ApprovalReplyOutcome:
    """What a reply did to the pending approvals, and the rows it decided."""

    action: DecisionAction
    decided: tuple[ApprovalLedgerDocument, ...] = ()
    # The decided rows approved with a change: the work makes each call again, asking anew.
    amended: tuple[ApprovalLedgerDocument, ...] = ()
    # How many approvals were waiting when the reply came in.
    waiting: int = 1


def ledger_outcome_text(outcome: ApprovalOutcome | None, action: ActionResult | None) -> str:
    """One line of ground truth for a ledger row."""
    if action is not None:
        return LEDGER_ACTION_TEXT[action]
    return "still pending" if outcome is None else LEDGER_OUTCOME_TEXT[outcome]


def classifier_history(prior: Sequence[MessageDict]) -> list[MessageDict]:
    """Keep the turns before a reply the approval classifier reads it against."""
    return list(prior[-HIL_CLASSIFIER_HISTORY_TURNS:])


async def resolve_pending_from_message(
    conversation_id: str,
    user_id: str,
    message: str,
    history: list[MessageDict] | None = None,
) -> ApprovalReplyOutcome | None:
    """Resolve the conversation's pending approval(s) from message; history is recent turns for the classifier.

    The action is "approve" when anything was approved, "deny" when only declined, "unrelated"
    when the reply is a new request (they stay pending); None when it decided nothing.
    """
    pending = await pending_approvals(conversation_id, user_id)
    consents = [item for item in pending if item.row.tool_name in SEPARATE_TURN_CONSENT_TOOLS]
    if consents:
        plain = read_plain_reply(message, {item.number for item in pending})
        if plain is not None:
            return await _apply_decisions(pending, user_id, _consent_decisions(plain, pending))
        # Anything but a plain answer lapses the question; the message runs as a new one.
        await _apply_decisions(
            consents,
            user_id,
            [
                BatchItemDecision(index=place, action="deny", feedback=CONSENT_LAPSED_FEEDBACK)
                # Equivalent under mutation: _apply_decisions skips an index past the list.
                for place in range(1, len(consents) + 1)  # pragma: no mutate
            ],
        )
        pending = [item for item in pending if item not in consents]
    if not pending:
        return None
    if len(pending) == 1:
        return await _resolve_single(pending[0], user_id, message, history)
    return await _resolve_batch(pending, user_id, message, history)


async def _resolve_single(
    pending: PendingApproval,
    user_id: str,
    message: str,
    history: list[MessageDict] | None,
) -> ApprovalReplyOutcome | None:
    record = pending.row
    plain = read_plain_reply(message, {pending.number})
    if plain is not None:
        decisions = [BatchItemDecision(index=1, action=plain.decision)]
    else:
        action_detail = build_action_detail(record.summary, record.args)
        result = await interpret_decision_message(message, {pending.number: action_detail}, history)
        if result is None:
            # The classifier errored. Leave the approval pending rather than abandon it —
            # a transient hiccup must not silently decline a legitimate pending action.
            return None
        if result.action == "unrelated":
            return ApprovalReplyOutcome(action="unrelated")
        decisions = [BatchItemDecision(index=1, action=result.action, feedback=result.feedback)]
    return await _apply_decisions([pending], user_id, decisions)


async def _resolve_batch(
    pending: list[PendingApproval],
    user_id: str,
    message: str,
    history: list[MessageDict] | None,
) -> ApprovalReplyOutcome | None:
    """Apply a per-item classification of message to the pending batch.

    Each decision commits through decide_ledger, one by one.
    """
    plain = read_plain_reply(message, {item.number for item in pending})
    if plain is not None:
        decisions = _plain_decisions(plain, pending)
    else:
        actions = {
            item.number: build_action_detail(item.row.summary, item.row.args) for item in pending
        }
        result = await interpret_batch_decision_message(message, actions, history)
        if result.unrelated:
            return ApprovalReplyOutcome(action="unrelated")
        decisions = result.decisions
    return await _apply_decisions(pending, user_id, decisions)


def _consent_decisions(
    plain: PlainReply, pending: list[PendingApproval]
) -> list[BatchItemDecision]:
    """Apply a plain reply; a consent it does not name while others wait, or one past its window, lapses."""
    now = datetime.now(UTC)
    decisions = _plain_decisions(plain, pending)
    for decision in decisions:
        row = pending[decision.index - 1].row
        if row.tool_name not in SEPARATE_TURN_CONSENT_TOOLS:
            continue
        named = pending[decision.index - 1].number in plain.items or len(pending) == 1
        asked = row.created_at
        fresh = asked is not None and now - asked <= CONSENT_REPLY_WINDOW
        if decision.action == "approve" and not (named and fresh):
            decision.action, decision.feedback = "deny", CONSENT_LAPSED_FEEDBACK
    # A consent the reply did not answer lapses too: only the next message may answer it.
    answered = {decision.index for decision in decisions}
    decisions.extend(
        BatchItemDecision(index=place, action="deny", feedback=CONSENT_LAPSED_FEEDBACK)
        for place, item in enumerate(pending, 1)
        if item.row.tool_name in SEPARATE_TURN_CONSENT_TOOLS and place not in answered
    )
    return decisions


def _plain_decisions(plain: PlainReply, pending: list[PendingApproval]) -> list[BatchItemDecision]:
    """Apply a plain yes/no to the approvals it names by number, or to every one when it names none."""
    return [
        BatchItemDecision(index=place, action=plain.decision)
        for place, item in enumerate(pending, 1)
        if not plain.items or item.number in plain.items
    ]


async def _apply_decisions(
    pending: list[PendingApproval],
    user_id: str,
    decisions: list[BatchItemDecision],
) -> ApprovalReplyOutcome | None:
    """Commit every in-range decision on its pending approval; None when none of them committed.

    Only a decision the log took is acknowledged: one an expiry or another tap beat is not this reply's.
    """
    approved: list[ApprovalLedgerDocument] = []
    denied: list[ApprovalLedgerDocument] = []
    amended: list[ApprovalLedgerDocument] = []
    for decision in decisions:
        if decision.action == "leave" or not 1 <= decision.index <= len(pending):
            continue
        record = pending[decision.index - 1].row
        if not await _committed(record.approval_id, user_id, decision.action, decision.feedback):
            continue
        (approved if decision.action == "approve" else denied).append(record)
        if decision.action == "approve" and decision.feedback:
            amended.append(record)
    if not (approved or denied):
        return None
    return ApprovalReplyOutcome(
        action="approve" if approved else "deny",
        decided=(*approved, *denied),
        amended=tuple(amended),
        waiting=len(pending),
    )


async def interpret_batch_decision_message(
    message: str,
    actions: Mapping[int, str],
    history: list[MessageDict] | None = None,
) -> BatchDecisionResult:
    """Classify a chat reply against several pending approvals, per item; JEV failing leaves them all pending."""
    try:
        verdicts, _in, _out = await ask_jev_reply(message, actions, history)
    except Exception as e:  # the one classifier failed: nothing is decided on a guess
        _log_jev_failure(e)
        return BatchDecisionResult(unrelated=False)
    return batch_from_jev_reply(settle_reply(verdicts), message)


async def interpret_decision_message(
    message: str,
    action: Mapping[int, str],
    history: list[MessageDict] | None = None,
) -> DecisionResult | None:
    """Classify a chat reply against one pending approval, under its number; None leaves it pending, as does JEV failing."""
    try:
        verdicts, _in, _out = await ask_jev_reply(message, action, history)
    except Exception as e:  # the one classifier failed: nothing is decided on a guess
        _log_jev_failure(e)
        return None
    return decision_from_jev_reply(settle_reply(verdicts)[0], message)


def decision_from_jev_reply(choice: ReplyChoice, message: str) -> DecisionResult | None:
    """Map one settled JEV choice onto the single-approval result; leave is None.

    A deny or a yes with a change carries the reply verbatim: JEV returns no text,
    and the user's own words are the change the agent needs.
    """
    match choice:
        case ReplyChoice.APPROVE:
            return DecisionResult(action="approve")
        case ReplyChoice.AMEND:
            return DecisionResult(action="approve", feedback=message)
        case ReplyChoice.DENY:
            return DecisionResult(action="deny", feedback=message)
        case ReplyChoice.UNRELATED:
            return DecisionResult(action="unrelated")
        case ReplyChoice.LEAVE:
            return None
        case _:
            assert_never(choice)


def batch_from_jev_reply(choices: list[ReplyChoice], message: str) -> BatchDecisionResult:
    """Map settled JEV choices onto the per-item batch result (1-based indexes)."""
    if all(choice is ReplyChoice.UNRELATED for choice in choices):
        return BatchDecisionResult(unrelated=True)
    decisions = []
    for index, choice in enumerate(choices, start=1):
        match choice:
            case ReplyChoice.APPROVE:
                decisions.append(BatchItemDecision(index=index, action="approve"))
            case ReplyChoice.AMEND:
                decisions.append(BatchItemDecision(index=index, action="approve", feedback=message))
            case ReplyChoice.DENY:
                decisions.append(BatchItemDecision(index=index, action="deny", feedback=message))
            case ReplyChoice.LEAVE | ReplyChoice.UNRELATED:
                decisions.append(BatchItemDecision(index=index, action="leave"))
            case _:
                assert_never(choice)
    return BatchDecisionResult(unrelated=False, decisions=decisions)


# --- internals -----------------------------------------------------------------


def _log_jev_failure(error: Exception) -> None:
    log.error(
        f"{LogTag.HIL} JEV reply classifier failed; the approvals stay pending",
        error=str(error),
        error_type=type(error).__name__,
    )


async def _committed(
    approval_id: str, user_id: str, decision: ApprovalDecision, feedback: str | None
) -> bool:
    """Decide one approval as the card would; False when the log already held another decision."""
    result = await decide_ledger(
        approval_id, user_id=user_id, kind=decision, feedback=feedback, via="chat"
    )
    if not result.committed:
        log.warning(
            f"{LogTag.HIL} Ledger bot decision lost the race",
            approval_id=approval_id,
            outcome=ledger_outcome_text(result.outcome, result.action),
        )
    return result.committed
