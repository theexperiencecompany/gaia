"""Whether a plain yes confirms an irreversible action asked in a question.

A question is answered through answer_open_item (open_items.py), never by reading a message
against it. A yes confirms an irreversible action only as a plain, fresh answer.
"""

from datetime import datetime

from app.constants.waits import IRREVERSIBLE_CONFIRM_WINDOW
from app.models.wait_models import WaitDocument
from app.services.hil.reply_grammar import read_plain_reply


def confirms_irreversible(question: WaitDocument, message: str, now: datetime) -> bool:
    """Return whether the message is a plain yes to the question, inside the confirmation window."""
    return (
        read_plain_reply(message) == "approve"
        and now - question.created_at <= IRREVERSIBLE_CONFIRM_WINDOW
    )
