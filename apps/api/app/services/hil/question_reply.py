"""Read a user's message in the asking chat as the answer to GAIA's open question, through the reply classifier.

Only a real answer counts: a message JEV does not read as answering the question leaves it
open and runs as the new request it is. Even a plain "yes" goes to JEV, since it answers
"delete them?" but not "which one?". A yes confirms an irreversible action only as a plain,
fresh answer. A question sent to another chat is answered there through open_items.py.
"""

from datetime import datetime

from app.constants.hil import HIL_JEV_ANSWER_LINE, HIL_JEV_ANSWER_QUESTION_KEY
from app.constants.log_tags import LogTag
from app.constants.waits import IRREVERSIBLE_CONFIRM_WINDOW
from app.models.jev_models import JevDecisionsResponse
from app.models.wait_models import WaitDocument
from app.services.hil.jev_client import post_decisions
from app.services.hil.prompts import JEV_ANSWER_QUESTION, JEV_ANSWER_QUESTIONS_VERSION
from app.services.hil.reply_grammar import read_plain_reply
from app.services.question_service import open_question_in
from shared.py.wide_events import log


def answer_request(
    message: str, question: str
) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    """Build the Decisions (state, questions) asking whether the message answers the question."""
    state: dict[str, object] = {"question": question, "reply": message}
    return state, {HIL_JEV_ANSWER_QUESTION_KEY: JEV_ANSWER_QUESTION}


def read_answer(body: JevDecisionsResponse) -> bool:
    """Return whether JEV's answer says the message answers the question; raise when unreadable."""
    probability = body.noul(HIL_JEV_ANSWER_QUESTION_KEY)
    log.info(
        f"{LogTag.HIL} JEV answer classifier",
        hil={"answer_p": round(probability, 3), "version": JEV_ANSWER_QUESTIONS_VERSION},
    )
    return probability >= HIL_JEV_ANSWER_LINE


async def answers_question(message: str, question: str) -> bool:
    """Return whether the message answers the question; a JEV failure propagates for the retry."""
    return read_answer(await post_decisions(*answer_request(message, question)))


async def question_answered_in_chat(
    user_id: str, conversation_id: str, message: str
) -> WaitDocument | None:
    """Return the conversation's open question when the user's message answers it; the caller closes it once used."""
    question = await open_question_in(user_id, conversation_id)
    if question is None or not await answers_question(message, question.subject_name):
        return None
    return question


def confirms_irreversible(question: WaitDocument, message: str, now: datetime) -> bool:
    """Return whether the message is a plain yes to the question, inside the confirmation window."""
    return (
        read_plain_reply(message) == "approve"
        and now - question.created_at <= IRREVERSIBLE_CONFIRM_WINDOW
    )
