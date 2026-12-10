"""Read a reply that is a plain yes or no, with no model.

The instant path (open_items.py) and the gate read it: a whole reply that is one of
the plain words answers the one approval waiting; anything else is the chat agent's to read.
"""

from app.constants.hil import HIL_PLAIN_REPLY_WORDS, ApprovalDecision

_DECORATION = "*_~`.! "


def read_plain_reply(message: str) -> ApprovalDecision | None:
    """Return the decision a reply that is only a plain yes or no gives, else None."""
    return HIL_PLAIN_REPLY_WORDS.get(message.strip(_DECORATION).lower())
