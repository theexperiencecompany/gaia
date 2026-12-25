"""How GAIA follows a mail thread: when it nudges, when it lets go, and what it may write."""

from datetime import timedelta
from typing import Final

#: A thread closes this long after its last news. 94% of the replies users did send came by then.
THREAD_QUIET: Final[timedelta] = timedelta(days=7)
#: Business days the user waits for an answer before GAIA drafts a nudge, and the hour it does.
NUDGE_AFTER_BUSINESS_DAYS: Final[int] = 3
NUDGE_HOUR: Final[int] = 9

#: How old the newest message may be to still count as news on a thread no look has read before.
FIRST_LOOK_NEWS: Final[timedelta] = timedelta(days=1)

#: News this close to the user's next brief waits for it, however urgent.
BRIEF_IS_NEAR: Final[timedelta] = timedelta(hours=2)

#: The hour, on the user's clock, at which followed threads are read for mail no event told of.
MAIL_SWEEP_HOUR: Final[int] = 5
#: The hour at which questions about threads are asked together, for a user no brief will ask.
QUESTIONS_HOUR: Final[int] = 9

#: The minute of each hour at which code looks for users whose sweep or questions are due.
MAIL_CLOCK_MINUTE: Final[int] = 10

#: The longest line a list shows of what happened, and the longest question about it. The prompt
#: asks for less, so an answer a word over does not go back.
HAPPENED_MAX_CHARS: Final[int] = 110
QUESTION_MAX_CHARS: Final[int] = 200
SEND_QUESTION_MAX_CHARS: Final[int] = 70
BECAUSE_MAX_CHARS: Final[int] = 140
THEIR_WORDS_MAX_CHARS: Final[int] = 120
#: Where a fact on a free time was read, as the user is told.
CALENDAR_SOURCE: Final[str] = "Your calendar"
#: How many answers a question can offer to pick from, and how long one is.
CHOICES_MIN: Final[int] = 2
CHOICES_MAX: Final[int] = 4
CHOICE_MAX_CHARS: Final[int] = 40
#: The hour of the next morning at which something the user put off is shown again.
ASK_AGAIN_HOUR: Final[int] = 8

#: What a look's model call is booked under.
MAIL_THREAD_LABEL: Final[str] = "mail_thread_look"

#: What a look is told when the user read the draft and wants it another way.
DRAFT_CHANGE_ASKED: Final[str] = (
    "They read the draft you wrote and want it changed. They said: {words}\n"
    "Write the draft again with that change. They see the new one at once, so tell_now is false."
)

GMAIL_CREATE_DRAFT_TOOL: Final[str] = "GMAIL_CREATE_EMAIL_DRAFT"
GMAIL_UPDATE_DRAFT_TOOL: Final[str] = "GMAIL_UPDATE_DRAFT"
GMAIL_REPLY_TOOL: Final[str] = "GMAIL_REPLY_TO_THREAD"
GMAIL_DELETE_DRAFT_TOOL: Final[str] = "GMAIL_DELETE_DRAFT"

#: Most of one message's words, and how many of a thread's messages, one decision reads.
MAIL_BODY_MAX_CHARS: Final[int] = 6_000
MAIL_MESSAGES_READ: Final[int] = 20
#: Days ahead whose free times a reply may offer, and the hours of the day that count.
FREE_TIME_DAYS: Final[int] = 7
FREE_TIME_FROM_HOUR: Final[int] = 9
FREE_TIME_TO_HOUR: Final[int] = 19
#: A gap shorter than this is no time to offer.
FREE_TIME_SHORTEST: Final[timedelta] = timedelta(minutes=30)
