"""Broadcasts: one email to many people, written in Mailroom and sent a little at a time."""

from datetime import timedelta
from enum import StrEnum
from typing import Final


class BroadcastStatus(StrEnum):
    """Where a broadcast is; only a draft can change, and only a sending one owes email."""

    DRAFT = "draft"
    SENDING = "sending"
    PAUSED = "paused"
    SENT = "sent"
    CANCELLED = "cancelled"


class RecipientStatus(StrEnum):
    """What became of one person's copy."""

    WAITING = "waiting"
    OWED = "owed"
    #: Turned news or all email off since the broadcast started, or has no address that can receive.
    SKIPPED = "skipped"


class AudiencePlan(StrEnum):
    """What a person has paid: something now, something once, or nothing."""

    PAYING = "paying"
    LAPSED = "lapsed"
    NEVER_PAID = "never_paid"


#: What each email's html holds in place of the reader's own link and first name.
UNSUBSCRIBE_SLOT: Final = "{{unsubscribe_url}}"
NAME_SLOT: Final = "{{name}}"
NAMELESS: Final = "there"
#: Gmail cuts an email off a little past this, and the unsubscribe link is at the end.
LONGEST_HTML: Final = 100_000
#: A broadcast's key is its name and seven more, and a link's step holds 64.
LONGEST_NAME: Final = 50

#: Cloudflare's daily limit for the whole account, counted per UTC day.
EMAILS_PER_DAY: Final = 2000
#: Kept back for every other email, the sign-in codes WorkOS sends and the outbox never sees included.
RESERVED_PER_DAY: Final = 500
DEFAULT_PER_DAY: Final = 500
EMAILS_PER_RUN: Final = 50
#: Mailing many people unseen for this long is what gets a sender blocked.
LONG_UNSEEN: Final = timedelta(days=90)
#: How far the number of people may move between the count someone confirmed and the send.
PEOPLE_DRIFT: Final = 0.05
PEOPLE_DRIFT_FLOOR: Final = 5
MAILROOM_HEADER: Final = "X-Mailroom-Token"
