"""Performing a tapped bot card button.

A button carries only an opaque id; the operation lives server-side
(card_action_store), so a button fits every platform's payload limit and a
forged id does nothing for another user. Each operation runs through the same
service the web card uses.
"""

from collections.abc import Mapping
from typing import Literal

from pydantic import JsonValue

from app.constants.chat import ConversationSource
from app.constants.log_tags import LogTag
from app.models.mail_models import GmailToolResult
from app.schemas.bot_cards import BotCardActionOutcome, BotCardActionResult, BotCardEntry
from app.schemas.hil_schemas import ApprovalDecisionRequest
from app.services.bot.card_action_store import (
    ApprovalCardAction,
    CardActionKind,
    SendEmailCardAction,
    TaskAnswerCardAction,
    claim_card_action,
    load_card,
    load_card_action,
    restore_card_action,
    spend_card_action,
    store_card,
)
from app.services.bot.card_settle import settle_card
from app.services.bot.task_buttons import answer_from_button
from app.services.hil.errors import (
    ApprovalRequestForbiddenError,
    ApprovalRequestNotFoundError,
)
from app.services.hil.ledger_decide import decide_ledger_card
from app.services.mail.mail_service import EmailContent, send_draft, send_email
from app.services.tasks.answer_place import answering_in
from shared.py.wide_events import log

_EXPIRED = BotCardActionResult(
    outcome=BotCardActionOutcome.EXPIRED, message="This button has expired. Ask GAIA again."
)


async def perform_card_action(
    action_id: str, user_id: str, platform: ConversationSource
) -> BotCardActionResult:
    """Perform the tapped button for user_id and return the updated card state.

    A button is spent once its operation lands; a failed one stays tappable. Another
    user's id reads as expired, so a button's existence is never confirmed to them.
    """
    action = await load_card_action(action_id)
    if action is None or action.user_id != user_id:
        return _EXPIRED

    log.set(bot_card_action={"kind": action.kind.value, "platform": platform.value})
    if isinstance(action, SendEmailCardAction):
        return await _perform_send_email(action_id, action)
    if isinstance(action, TaskAnswerCardAction):
        with answering_in(platform):
            answered = await answer_from_button(action_id, action)
        log.set_ns("bot_card_action", outcome=answered.outcome.value)
        return answered

    with answering_in(platform):
        result, state_override = await _decide_approval(action)
    log.set_ns("bot_card_action", outcome=result.outcome.value)
    if result.outcome is BotCardActionOutcome.FAILED:
        return result

    await spend_card_action(action_id)
    # Only redraw the card when we know the decided outcome; otherwise leave it untouched.
    if result.outcome is BotCardActionOutcome.ALREADY_DONE and state_override is None:
        return result
    card = await _settle_stored_card(
        action, action_id, result.outcome, state_override=state_override
    )
    return result.model_copy(update={"card": card})


async def _perform_send_email(action_id: str, expected: SendEmailCardAction) -> BotCardActionResult:
    """Claim the send token before sending; restore it only when the send provably did not happen."""
    claimed, ttl = await claim_card_action(action_id)
    if not isinstance(claimed, SendEmailCardAction) or claimed.user_id != expected.user_id:
        log.set_ns("bot_card_action", outcome=BotCardActionOutcome.EXPIRED.value)
        return _EXPIRED
    try:
        sent = await _send_email(claimed)
    except Exception:
        await restore_card_action(action_id, claimed, ttl)
        raise
    if sent.successful:
        log.set_ns("bot_card_action", outcome=BotCardActionOutcome.DONE.value)
        card = await _settle_stored_card(claimed, action_id, BotCardActionOutcome.DONE)
        return BotCardActionResult(
            outcome=BotCardActionOutcome.DONE,
            message=f"Email sent to {', '.join(claimed.to)}.",
            card=card,
        )
    log.warning(
        f"{LogTag.MAIL} Bot card email send failed",
        error=sent.error,
        outcome_unknown=sent.outcome_unknown,
    )
    log.set_ns("bot_card_action", outcome=BotCardActionOutcome.FAILED.value)
    if sent.outcome_unknown:
        message = (
            "Couldn't confirm the email was sent. Check your Sent folder before sending it again."
        )
    elif await restore_card_action(action_id, claimed, ttl):
        return BotCardActionResult(
            outcome=BotCardActionOutcome.FAILED,
            message="Couldn't send the email. Try again, or send it from GAIA.",
        )
    else:
        message = "Couldn't send the email. Send it from GAIA instead."
    card = await _settle_stored_card(claimed, action_id, BotCardActionOutcome.EXPIRED)
    return BotCardActionResult(outcome=BotCardActionOutcome.FAILED, message=message, card=card)


async def _settle_stored_card(
    action: ApprovalCardAction | SendEmailCardAction,
    action_id: str,
    outcome: BotCardActionOutcome,
    *,
    state_override: Mapping[str, JsonValue] | None = None,
) -> BotCardEntry | None:
    """Settle the tapped card, keep the new state for its other buttons, and return it."""
    card = await load_card(action.card_id)
    if card is None:
        return None
    settled = settle_card(card, action_id, action.kind, outcome, state_override=state_override)
    await store_card(action.card_id, settled)
    return settled


async def _decide_approval(
    action: ApprovalCardAction,
) -> tuple[BotCardActionResult, Mapping[str, JsonValue] | None]:
    decision: Literal["approve", "deny"] = (
        "approve" if action.kind is CardActionKind.APPROVE else "deny"
    )
    try:
        outcome = await decide_ledger_card(
            action.approval_id,
            user_id=action.user_id,
            tap=ApprovalDecisionRequest(decision=decision),
        )
    except (ApprovalRequestNotFoundError, ApprovalRequestForbiddenError):
        return (
            BotCardActionResult(
                outcome=BotCardActionOutcome.ALREADY_DONE,
                message="This request was already decided.",
            ),
            None,
        )
    if not outcome.committed:
        state: Mapping[str, JsonValue] | None = (
            {"status": outcome.outcome.value, "outcome": outcome.outcome.value}
            if outcome.outcome is not None
            else None
        )
        return (
            BotCardActionResult(
                outcome=BotCardActionOutcome.ALREADY_DONE,
                message="This request was already decided.",
            ),
            state,
        )
    return (
        BotCardActionResult(
            outcome=BotCardActionOutcome.DONE,
            message="Approved." if decision == "approve" else "Denied.",
        ),
        None,
    )


async def _send_email(action: SendEmailCardAction) -> GmailToolResult:
    if action.draft_id:
        return await send_draft(user_id=action.user_id, draft_id=action.draft_id)
    return await send_email(
        user_id=action.user_id,
        to=action.to[0],
        content=EmailContent(
            subject=action.subject_line,
            body=action.body,
            extra_recipients=action.to[1:],
            cc_list=action.cc,
            bcc_list=action.bcc,
        ),
        thread_id=action.thread_id,
    )
