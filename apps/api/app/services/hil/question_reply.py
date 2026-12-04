"""Read a user's message as the answer to GAIA's open question, through the reply classifier.

Only a real answer counts: a message the HIL reply classifier (jev_reply) reads as unrelated,
or is unsure of, leaves the question open and runs as the new request it is. A reply in the
prompt's own grammar ("yes", "no") is an answer with no model. In a bot chat a reply that
leads with a question's number answers that one; a bare reply can answer only the one open
question there. A yes confirms an irreversible action only as a plain, fresh answer.
"""

from collections.abc import Sequence
from datetime import datetime

from app.constants.hil import ReplyChoice
from app.constants.waits import IRREVERSIBLE_CONFIRM_WINDOW
from app.db.repositories.conversations import conversation_repository
from app.models.chat_models import SourceCategory
from app.models.message_models import MessageDict
from app.models.wait_models import WaitDocument
from app.services.delivery.chat_channel import bot_chat_address
from app.services.hil.jev_reply import ask_jev_reply, settle_reply
from app.services.hil.reply_grammar import read_numbered_answer, read_plain_reply
from app.services.question_service import (
    close_question,
    open_question_in,
    questions_sent_to,
    resume_with_answer,
)

#: The classifier's choices that leave a question unanswered: a new request, or no reading.
_NOT_AN_ANSWER = frozenset({ReplyChoice.UNRELATED, ReplyChoice.LEAVE})


async def answers_question(
    message: str, question: str, history: Sequence[MessageDict] | None = None
) -> bool:
    """Return whether the message answers the question.

    A classifier failure propagates, as an approval reply's does: the retry reads it again.
    """
    if read_plain_reply(message, ()) is not None:
        return True
    verdicts, _in, _out = await ask_jev_reply(
        message, {1: f"Answer GAIA's question: {question}"}, list(history or ())
    )
    [choice] = settle_reply(verdicts)
    return choice not in _NOT_AN_ANSWER


async def answer_in_chat(user_id: str, conversation_id: str, message: str) -> WaitDocument | None:
    """Close the conversation's open question when the user's message answers it, and return it."""
    question = await open_question_in(user_id, conversation_id)
    if question is None or not await answers_question(message, question.subject_name):
        return None
    return question if await close_question(question, "reply") else None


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
