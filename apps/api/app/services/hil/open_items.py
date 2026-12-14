"""What GAIA waits on from the user in one conversation, and the one way to answer each item.

Approvals are the ones the conversation's log has waiting (pending.py), and the ones GAIA's
background work sent to this bot chat (notify.py addresses them), which carry no number: a
reply decides them as "yes" or by what the AI reads. A drafted workflow is an approval of the
create_drafted_workflow call. Questions are the ones GAIA's background work sent to this bot
chat likewise; a question asked in a chat is in that chat's own thread and answered there
(question_reply.py). Every answer goes through the
resolver its kind already has: decide_ledger for approvals, resume_with_answer for questions.
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from app.constants.chat import BOT_CONVERSATION_SOURCES
from app.constants.hil import (
    CONSENT_LAPSED_FEEDBACK,
    CONSENT_REPLY_WINDOW,
    HIL_APPROVAL_TIMEOUT_SECONDS,
    SEPARATE_TURN_CONSENT_TOOLS,
    ApprovalDecision,
)
from app.constants.waits import QUESTION_TTL
from app.constants.workflows import CREATE_DRAFTED_WORKFLOW_TOOL
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversations import conversation_repository
from app.models.hil_models import ApprovalLedgerDocument
from app.models.wait_models import WaitDocument
from app.services import question_service
from app.services.conversation.ports import PlainReplyAnswer
from app.services.delivery.chat_channel import bot_chat_address
from app.services.hil.errors import OpenItemRefusedError
from app.services.hil.ledger_decide import decide_ledger
from app.services.hil.pending import pending_approvals
from app.services.hil.prompts import INSTANT_DENY_FACT
from app.services.hil.reply_grammar import PlainDecisions, read_plain_decisions


class OpenItemKind(StrEnum):
    """What an open item asks of the user."""

    APPROVAL = "approval"
    WORKFLOW_DRAFT = "workflow_draft"
    QUESTION = "question"


@dataclass(frozen=True)
class OpenItem:
    """One thing GAIA waits on; number is the one a bot's approval prompt shows it under."""

    id: str
    kind: OpenItemKind
    owner: str
    summary: str
    created_at: datetime | None
    expires_at: datetime | None
    number: int | None = None
    # A separate-turn consent: only the user's own plain reply, or the card, approves it.
    consent: bool = False


@dataclass(frozen=True)
class ItemAnswer:
    """An answer to one open item: a decision for an approval, or words for a question.

    change is only what the user asked to be different, with a yes or instead of it with a no.
    """

    decision: ApprovalDecision | None = None
    change: str | None = None
    answer: str | None = None


async def open_items(user_id: str, conversation_id: str) -> list[OpenItem]:
    """Return what waits on the user in this conversation: approvals in the log's order, then questions, oldest first."""
    approvals, sent_approvals, questions = await asyncio.gather(
        pending_approvals(conversation_id, user_id),
        _approvals_sent_here(user_id, conversation_id),
        _questions_sent_here(user_id, conversation_id),
    )
    own = {pending.row.approval_id for pending in approvals}
    return [
        *(_approval_item(pending.row, pending.number) for pending in approvals),
        *(_approval_item(row, None) for row in sent_approvals if row.approval_id not in own),
        *map(_question_item, questions),
    ]


async def answer_open_item(
    user_id: str, conversation_id: str, item_id: str, answer: ItemAnswer
) -> bool:
    """Answer one item open here through its kind's resolver; False when a decision or answer came first.

    Raises OpenItemRefusedError for an item not open here, an answer of the wrong shape, or a
    yes to a consent, which only the user's own plain reply or the card may give.
    """
    item = next(
        (
            open_item
            for open_item in await open_items(user_id, conversation_id)
            if open_item.id == item_id
        ),
        None,
    )
    if item is None:
        raise OpenItemRefusedError(f"Nothing with id {item_id!r} is waiting in this chat.")
    if item.kind is OpenItemKind.QUESTION:
        if not answer.answer:
            raise OpenItemRefusedError("A question is answered with the user's words, in answer.")
        question = next(
            (
                sent
                for sent in await _questions_sent_here(user_id, conversation_id)
                if sent.id == item_id
            ),
            None,
        )
        if question is None:
            # Answered elsewhere since the list was read: nothing is left to resume.
            return False
        return await question_service.resume_with_answer(question, answer.answer, "reply")
    if answer.decision is None:
        raise OpenItemRefusedError("An approval is answered with a decision: approve or deny.")
    if item.consent and answer.decision == "approve":
        raise OpenItemRefusedError(
            "This one changes what GAIA may do without asking, so only the user's own plain yes "
            "or the card approves it."
        )
    decided = await decide_ledger(
        item.id, user_id=user_id, kind=answer.decision, feedback=answer.change, via="chat"
    )
    return decided.committed


async def answer_plain_reply(
    conversation_id: str, user_id: str, message: str
) -> PlainReplyAnswer | None:
    """Decide in code a message made only of plain decisions, by the numbers the user saw; lapse each consent past its window.

    None when it decided nothing: then the message is the chat agent's to read against the open items.
    """
    now = datetime.now(UTC)
    waiting: list[OpenItem] = []
    for item in await open_items(user_id, conversation_id):
        if item.consent and not _fresh(item, now):
            await decide_ledger(
                item.id, user_id=user_id, kind="deny", feedback=CONSENT_LAPSED_FEEDBACK, via="chat"
            )
        else:
            waiting.append(item)
    plain = read_plain_decisions(message)
    chosen = None if plain is None else _chosen(plain, waiting)
    if not chosen:
        return None
    decided = [
        (item, decision)
        for item, decision in chosen
        if (await decide_ledger(item.id, user_id=user_id, kind=decision, via="chat")).committed
    ]
    if not decided:
        # A card tap or the expiry came first: the reply reads as typed.
        return None
    if any(decision == "approve" for _, decision in decided):
        # The approved work's result is the one reply.
        return PlainReplyAnswer(turn_fact=None)
    return PlainReplyAnswer(
        turn_fact=INSTANT_DENY_FACT.format(summary="; ".join(item.summary for item, _ in decided))
    )


def _chosen(
    plain: PlainDecisions, items: list[OpenItem]
) -> list[tuple[OpenItem, ApprovalDecision]] | None:
    """Pair each decision with the item it names; None when a number names no open approval.

    A decision naming no number decides only a lone open approval: with several open, which
    one it means is the AI's to read, and a yes to a question is too.
    """
    approvals = [item for item in items if item.kind is not OpenItemKind.QUESTION]
    if plain.every is not None:
        if len(items) != 1 or len(approvals) != 1:
            return None
        return [(approvals[0], plain.every)]
    if len(approvals) != len(items):
        # A batched message numbers its questions too, so a number may name one: the AI reads it.
        return None
    by_number = {item.number: item for item in approvals if item.number is not None}
    if any(number not in by_number for number, _ in plain.numbered):
        return None
    return [(by_number[number], decision) for number, decision in plain.numbered]


def _fresh(item: OpenItem, now: datetime) -> bool:
    return item.created_at is not None and now - item.created_at <= CONSENT_REPLY_WINDOW


def _approval_item(row: ApprovalLedgerDocument, number: int | None) -> OpenItem:
    return OpenItem(
        id=row.approval_id,
        kind=(
            OpenItemKind.WORKFLOW_DRAFT
            if row.tool_name == CREATE_DRAFTED_WORKFLOW_TOOL
            else OpenItemKind.APPROVAL
        ),
        owner=f"{row.owner_run_type}:{row.owner_id}" if row.owner_run_type else "this chat",
        summary=row.summary,
        created_at=row.created_at,
        expires_at=(
            row.created_at + timedelta(seconds=HIL_APPROVAL_TIMEOUT_SECONDS)
            if row.created_at is not None
            else None
        ),
        number=number,
        consent=row.tool_name in SEPARATE_TURN_CONSENT_TOOLS,
    )


def _question_item(question: WaitDocument) -> OpenItem:
    return OpenItem(
        id=question.id,
        kind=OpenItemKind.QUESTION,
        owner=f"{question.waiter.value}:{question.waiter_id}",
        summary=question.subject_name,
        created_at=question.created_at,
        expires_at=question.created_at + QUESTION_TTL,
    )


async def _approvals_sent_here(user_id: str, conversation_id: str) -> list[ApprovalLedgerDocument]:
    """Return the approvals GAIA's background work sent to this bot chat that still wait; none for any other conversation."""
    address = await _bot_chat_of(user_id, conversation_id)
    if address is None:
        return []
    sent = {
        row.approval_id: row
        for row in await approval_ledger_repository.list_addressed(user_id, address)
    }
    waiting: list[ApprovalLedgerDocument] = []
    for asked_in in sorted({row.conversation_id for row in sent.values()}):
        waiting.extend(
            sent[pending.row.approval_id]
            for pending in await pending_approvals(asked_in, user_id)
            if pending.row.approval_id in sent
        )
    return sorted(waiting, key=lambda row: row.created_at)


async def _bot_chat_of(user_id: str, conversation_id: str) -> str | None:
    """Return the bot chat address of the conversation, or None when it is not a bot chat."""
    source = await conversation_repository.get_source(conversation_id, user_id=user_id)
    if source not in BOT_CONVERSATION_SOURCES:
        return None
    return bot_chat_address(source, user_id)


async def _questions_sent_here(user_id: str, conversation_id: str) -> list[WaitDocument]:
    """Return the open questions sent to this conversation's bot chat; none for any other conversation."""
    address = await _bot_chat_of(user_id, conversation_id)
    if address is None:
        return []
    return await question_service.questions_sent_to(user_id, address)
