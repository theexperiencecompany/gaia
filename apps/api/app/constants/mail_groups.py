"""How the mail in an inbox is put in groups, and when many people asking the same get one answer."""

from datetime import timedelta
from enum import StrEnum
from typing import Final


class MailGroup(StrEnum):
    """What a mail is to the user, in the order the page shows them."""

    CUSTOMERS = "customers"
    PEOPLE = "people"
    CALENDAR = "calendar"
    RECEIPTS = "receipts"
    ALERTS = "alerts"
    NEWSLETTERS = "newsletters"
    OTHER = "other"


class ReplyKind(StrEnum):
    """What a reply GAIA wrote does; the user can let it send some of these by itself."""

    THANKS = "thanks"
    ANSWER = "answer"
    FOLLOW_UP = "follow_up"
    OTHER = "other"


#: How far back an inbox is sorted, and the most of it read at a time.
SORTED_WINDOW: Final = timedelta(days=3)
SORTED_MAX: Final = 200
SORTED_A_CALL: Final = 40
SORTED_KEPT: Final = timedelta(days=14)
#: An inbox sorted less than this ago is not sorted again because a page was opened.
SORT_AGAIN_AFTER: Final = timedelta(minutes=5)
SORT_CLAIM_PREFIX: Final = "mail_sorted:"
SORT_LABEL: Final = "mail_sort"
QUESTION_MAX_WORDS: Final = 10

#: From this many people on, one answer goes to all who asked the same.
SAME_QUESTION_FROM: Final = 3
#: Mails of theirs the answer is written from; the rest say the same.
SAME_QUESTION_READ: Final = 15
SAME_ANSWER_LABEL: Final = "same_answer"
SAME_ANSWER_ASK: Final = "What should I tell them?"
SAME_ANSWER_SEND: Final = "Send them this?"
SENT_AT_ONCE: Final = 5

#: Yeses in a row to one kind of reply, sent as GAIA wrote it, before it offers to send them itself.
TRUSTED_AFTER: Final = 3
#: Kinds that bind the user to nothing.
MAY_GO_BY_ITSELF: Final = frozenset({ReplyKind.THANKS, ReplyKind.ANSWER, ReplyKind.FOLLOW_UP})
#: How long one GAIA sends by itself is held first, so newer mail or the user can stop it.
GOES_BY_ITSELF_AFTER: Final = timedelta(minutes=2)
