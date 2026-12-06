"""Read a user's message as the answer to GAIA's open question, through the reply classifier.

Only a real answer counts: a message JEV does not read as answering the question leaves it
open and runs as the new request it is. Even a plain "yes" goes to JEV, since it answers
"delete them?" but not "which one?". In a bot chat a reply that leads with a question's
number answers that one; a bare reply can answer only the one open question there. A yes
confirms an irreversible action only as a plain, fresh answer.
"""

from collections.abc import Sequence
from datetime import datetime

from app.constants.hil import HIL_JEV_ANSWER_LINE, HIL_JEV_ANSWER_QUESTION_KEY
from app.constants.log_tags import LogTag
from app.constants.waits import IRREVERSIBLE_CONFIRM_WINDOW
from app.db.repositories.conversations import conversation_repository
from app.models.chat_models import SourceCategory
from app.models.jev_models import JevDecisionsResponse
from app.models.message_models import MessageDict
from app.models.wait_models import WaitDocument
from app.services.delivery.chat_channel import bot_chat_address
from app.services.hil.jev_client import post_decisions, with_recent_conversation
from app.services.hil.prompts import JEV_ANSWER_QUESTION, JEV_ANSWER_QUESTIONS_VERSION
from app.services.hil.reply_grammar import read_numbered_answer, read_plain_reply
from app.services.question_service import (
    open_question_in,
    questions_sent_to,
    resume_with_answer,
)
from shared.py.wide_events import log


def answer_request(
    message: str, question: str, history: Sequence[MessageDict] | None = None
) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    """Build the Decisions (state, questions) asking whether the message answers the question."""
    state = with_recent_conversation({"question": question, "reply": message}, history)
    return state, {HIL_JEV_ANSWER_QUESTION_KEY: JEV_ANSWER_QUESTION}


def read_answer(body: JevDecisionsResponse) -> bool:
    """Return whether JEV's answer says the message answers the question; raise when unreadable."""
    probability = body.noul(HIL_JEV_ANSWER_QUESTION_KEY)
    log.info(
        f"{LogTag.HIL} JEV answer classifier",
        hil={"answer_p": round(probability, 3), "version": JEV_ANSWER_QUESTIONS_VERSION},
    )
    return probability >= HIL_JEV_ANSWER_LINE


async def answers_question(
    message: str, question: str, history: Sequence[MessageDict] | None = None
) -> bool:
    """Return whether the message answers the question; a JEV failure propagates for the retry."""
    return read_answer(await post_decisions(*answer_request(message, question, history)))


async def question_answered_in_chat(
    user_id: str, conversation_id: str, message: str
) -> WaitDocument | None:
    """Return the conversation's open question when the user's message answers it; the caller closes it once used."""
    question = await open_question_in(user_id, conversation_id)
    if question is None or not await answers_question(message, question.subject_name):
        return None
    return question


async def awaits_bot_answer(conversation_id: str, user_id: str) -> bool:
    """Return whether a question GAIA's background work sent to this bot chat is open."""
    reply_to = await _bot_chat(conversation_id, user_id)
    return reply_to is not None and bool(await questions_sent_to(user_id, reply_to))


async def answer_from_bot_reply(
    conversation_id: str, user_id: str, message: str, history: Sequence[MessageDict]
) -> WaitDocument | None:
    """Answer the question sent to this bot chat that the reply names or, alone there, answers; resume its work."""
    reply_to = await _bot_chat(conversation_id, user_id)
    if reply_to is None:
        return None
    sent = await questions_sent_to(user_id, reply_to)
    numbered = read_numbered_answer(message, {q.number for q in sent if q.number is not None})
    if numbered is not None:
        question = next(q for q in sent if q.number == numbered.number)
        answer = numbered.answer
    elif len(sent) == 1 and await answers_question(message, sent[0].subject_name, history):
        question, answer = sent[0], message
    else:
        return None
    return question if await resume_with_answer(question, answer, "reply") else None


async def _bot_chat(conversation_id: str, user_id: str) -> str | None:
    """Return the bot chat this conversation is, where questions sent to the user arrive; None for any other."""
    source = await conversation_repository.get_source(conversation_id, user_id=user_id)
    if source is None or SourceCategory.from_source(source) is not SourceCategory.BOT:
        return None
    return bot_chat_address(source, user_id)


def confirms_irreversible(question: WaitDocument, message: str, now: datetime) -> bool:
    """Return whether the message is a plain yes to the question, inside the confirmation window."""
    plain = read_plain_reply(message, ())
    return (
        plain is not None
        and plain.decision == "approve"
        and now - question.created_at <= IRREVERSIBLE_CONFIRM_WINDOW
    )
