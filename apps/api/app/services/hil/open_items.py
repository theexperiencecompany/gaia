"""What GAIA waits on from the user in one conversation, and the one way to answer each item.

Approvals are the ones the conversation's log has waiting (pending.py), and the ones GAIA's
background work sent to this bot chat (notify.py addresses them), which carry no number: a
reply decides them as "yes" or by what the AI reads. A drafted workflow is an approval of the
create_drafted_workflow call. Questions are the ones asked in this conversation (ask_user) and
the ones GAIA's background work sent to this bot chat likewise. Every answer goes through the
resolver its kind already has: decide_ledger for approvals, resume_with_answer for questions;
a question the chat's own work asked is carried on by the next call_executor, which closes it.
"""

import asyncio
from collections.abc import Sequence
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
from app.constants.waits import QUESTION_TTL, WaiterKind
from app.constants.workflows import CREATE_DRAFTED_WORKFLOW_TOOL
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversations import conversation_repository
from app.models.hil_models import ApprovalLedgerDocument
from app.models.wait_models import WaitDocument
from app.services import question_service
from app.services.conversation.ports import PlainReplyAnswer
from app.services.delivery.chat_channel import bot_chat_address
from app.services.hil.answer_check import (
    Justification,
    SaidTurn,
    choice_refusal,
    load_said_turn,
    offers_choice,
    reason_refusal,
    untied_refusal,
    words_refusal,
)
from app.services.hil.describe import call_titles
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
    # The name it is about, as the user would say it ("WHOOP"): a reply naming it answers it.
    about: str | None = None
    # The names an approval's call gives what it acts on ("Saturday run"): naming one answers it too.
    titles: tuple[str, ...] = ()
    # The answers a question offered; an answer must be one of them.
    choices: tuple[str, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        """Every name a reply may call the item by."""
        return (self.about, *self.titles) if self.about else self.titles


@dataclass(frozen=True)
class ItemAnswer:
    """The chat agent's answer to one open item, with the reasons code checks before it stands.

    decision is an approval's; change is only what the user asked to be different. A question's
    answer is the user's own words, or the choice they made when it offered some. Not sure: nothing
    is answered, and the agent asks the user which they meant.
    """

    why: Justification
    sure: bool
    decision: ApprovalDecision | None = None
    change: str | None = None


class AnswerOutcome(StrEnum):
    """What became of an answer the checks let stand."""

    TAKEN = "taken"
    # Taken, and the chat's own work that asked is carried on by the agent's call_executor.
    TAKEN_FOR_CHAT = "taken_for_chat"
    # A decision or answer came first; nothing changed.
    ALREADY = "already"
    # The agent was not sure the message meant this item: nothing was answered.
    UNSURE = "unsure"


@dataclass(frozen=True)
class Answered:
    """An answer's outcome and the item it was for, as the user saw it."""

    outcome: AnswerOutcome
    summary: str


async def open_items(user_id: str, conversation_id: str) -> list[OpenItem]:
    """Return what waits on the user in this conversation: approvals in the log's order, then questions, oldest first."""
    approvals, sent_approvals, questions = await asyncio.gather(
        pending_approvals(conversation_id, user_id),
        _approvals_sent_here(user_id, conversation_id),
        _open_questions(user_id, conversation_id),
    )
    own = {pending.row.approval_id for pending in approvals}
    return [
        *(_approval_item(pending.row, pending.number) for pending in approvals),
        *(_approval_item(row, None) for row in sent_approvals if row.approval_id not in own),
        *map(_question_item, questions),
    ]


async def answer_open_item(
    user_id: str, conversation_id: str, item_id: str, answer: ItemAnswer, said: SaidTurn
) -> Answered:
    """Answer one item open here through its kind's resolver, once its reasons hold against said.

    Raises OpenItemRefusedError for an item not open here, an answer of the wrong shape, reasons
    that do not hold, or a yes to a consent, which only the user's own plain yes or the card gives.
    """
    waiting = await open_items(user_id, conversation_id)
    item = next((open_item for open_item in waiting if open_item.id == item_id), None)
    if item is None:
        raise OpenItemRefusedError(f"Nothing with id {item_id!r} is waiting in this chat.")
    if (refused := words_refusal(item, answer.why, said)) is not None:
        raise OpenItemRefusedError(refused)
    rivals = [other for other in waiting if other.id != item.id]
    if not answer.sure:
        # Asking "did you mean it?" about an older item turned a yes to something else into three messages.
        if (refused := untied_refusal(item, answer.why, said, rivals)) is not None:
            raise OpenItemRefusedError(refused)
        # Nothing is answered, so the reason and choice a commit needs are not asked for.
        return Answered(AnswerOutcome.UNSURE, item.summary)
    if (refused := reason_refusal(item, answer.why, said, rivals)) is not None:
        raise OpenItemRefusedError(refused)
    if item.kind is OpenItemKind.QUESTION:
        question = next(
            (
                sent
                for sent in await _open_questions(user_id, conversation_id)
                if sent.id == item_id
            ),
            None,
        )
        if question is None:
            # Answered elsewhere since the list was read: nothing is left to resume.
            return Answered(AnswerOutcome.ALREADY, item.summary)
        if question.waiter is WaiterKind.CHAT and question.waiter_id == conversation_id:
            return Answered(AnswerOutcome.TAKEN_FOR_CHAT, item.summary)
        # Only a question that offered choices takes one, and only once the check matched it to them.
        typed = answer.why.user_words
        meant = answer.why.choice if item.choices and answer.why.choice else typed
        resumed = await question_service.resume_with_answer(question, meant, "reply", typed=typed)
        return Answered(AnswerOutcome.TAKEN if resumed else AnswerOutcome.ALREADY, item.summary)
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
    return Answered(
        AnswerOutcome.TAKEN if decided.committed else AnswerOutcome.ALREADY, item.summary
    )


async def chat_question_answered(
    user_id: str,
    conversation_id: str,
    seq: int,
    answer_words: str,
    choice: str | None,
    requests: Sequence[str],
) -> WaitDocument | None:
    """Return the open question the chat's own work asked that the user's message at seq answers; None when none is.

    The hand-off resumes that work and closes the question together. It must quote the user's own
    words clear of the requests beside them (words_refusal) and pick an offered option when the
    question offered any; no word has to repeat the topic. The option picked names the question,
    else being the only one open.
    """
    said = await load_said_turn(conversation_id, user_id, seq)
    if said is None:
        return None
    asked = [
        question
        for question in await _open_questions(user_id, conversation_id)
        if question.waiter is WaiterKind.CHAT and question.waiter_id == conversation_id
    ]
    offering = [
        question
        for question in asked
        if choice is None or offers_choice(_question_item(question), choice)
    ]
    if len(offering) != 1:
        return None
    question = offering[0]
    item = _question_item(question)
    why = Justification(  # pragma: no mutate
        user_words=answer_words, anchor="follows", requests=tuple(requests)
    )
    if words_refusal(item, why, said) is not None or choice_refusal(item, choice) is not None:
        return None
    return question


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
        expires_at=row.created_at + timedelta(seconds=HIL_APPROVAL_TIMEOUT_SECONDS),
        number=number,
        consent=row.tool_name in SEPARATE_TURN_CONSENT_TOOLS,
        about=row.about,
        titles=call_titles(row.tool_name, row.args),
    )


def _question_item(question: WaitDocument) -> OpenItem:
    return OpenItem(
        id=question.id,
        kind=OpenItemKind.QUESTION,
        owner=f"{question.waiter.value}:{question.waiter_id}",
        summary=question.subject_name,
        created_at=question.created_at,
        expires_at=question.created_at + QUESTION_TTL,
        about=question.about,
        choices=tuple(question.choices),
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


async def _open_questions(user_id: str, conversation_id: str) -> list[WaitDocument]:
    """Return the open questions asked in this conversation, and those sent to its bot chat, oldest first."""
    asked_here = await question_service.questions_asked_in(user_id, conversation_id)
    address = await _bot_chat_of(user_id, conversation_id)
    sent_here = await question_service.questions_sent_to(user_id, address) if address else []
    by_id = {question.id: question for question in [*asked_here, *sent_here]}
    return sorted(by_id.values(), key=lambda question: question.created_at)
