"""The timeline's closed lists: who acted, how a thing ended and why, and how long an entry is kept."""

from datetime import timedelta
from enum import StrEnum


class Who(StrEnum):
    """Who made the thing happen."""

    USER = "user"
    STAFF = "staff"
    GAIA = "gaia"
    SCHEDULE = "schedule"
    #: A connected app or a payment seller, through its webhook.
    APP = "app"
    SYSTEM = "system"


class Result(StrEnum):
    """How a thing ended; OPEN until it does."""

    OPEN = "open"
    DONE = "done"
    #: It said it was done, and nothing proves it.
    UNCONFIRMED = "unconfirmed"
    #: It ended with nothing to do.
    NOTHING = "nothing"
    #: GAIA would not do it.
    REFUSED = "refused"
    FAILED = "failed"
    #: It started and never ended.
    DIED = "died"
    #: It was due and never started.
    MISSED = "missed"


class Why(StrEnum):
    """Why a thing did not simply get done."""

    # nothing
    NO_MATCH = "no_match"
    #: It matched, and the thing's own rule said this one was not worth acting on.
    FILTERED_OUT = "filtered_out"
    DUPLICATE = "duplicate"
    ALREADY_HANDLED = "already_handled"
    NOTHING_NEW = "nothing_new"
    SILENCED_BY_USER = "silenced_by_user"
    STOPPED_BY_USER = "stopped_by_user"
    NOT_FOR_GAIA = "not_for_gaia"
    # refused
    NO_PLAN = "no_plan"
    LIMIT_REACHED = "limit_reached"
    NOT_CONNECTED = "not_connected"
    PAUSED = "paused"
    DENIED = "denied"
    NOT_ALLOWED = "not_allowed"
    AWAITING_ANSWER = "awaiting_answer"
    NEVER_ANSWERED = "never_answered"
    WITHDRAWN = "withdrawn"
    ACCOUNT_LEAVING = "account_leaving"
    USER_AWAY = "user_away"
    SETUP_UNFINISHED = "setup_unfinished"
    # failed
    TIMED_OUT = "timed_out"
    SERVICE_DOWN = "service_down"
    SERVICE_REJECTED = "service_rejected"
    SIGN_IN_EXPIRED = "sign_in_expired"
    TOO_LARGE = "too_large"
    MODEL_FAILED = "model_failed"
    BAD_INPUT = "bad_input"
    OUR_ERROR = "our_error"
    #: No reason fits; details carry the service's own code and message, and it is alerted.
    UNKNOWN = "unknown"
    # died, missed
    SERVER_RESTARTED = "server_restarted"
    LOST = "lost"
    NEVER_QUEUED = "never_queued"
    # open, held on purpose
    QUIET_HOURS = "quiet_hours"
    FOR_BRIEF = "for_brief"
    USER_BUSY = "user_busy"


class Kind(StrEnum):
    """Work the timeline follows from start to end, as noun.verb. A plain change is named by its table instead."""

    WORKFLOW_RAN = "workflow.ran"
    WORKFLOW_SKIPPED = "workflow.skipped"
    WORKFLOW_PLANNED = "workflow.planned"
    TODO_RAN = "todo.ran"
    TODO_SKIPPED = "todo.skipped"
    WORK_RAN = "work.ran"
    WORK_RESUMED = "work.resumed"
    MESSAGE_ANSWERED = "message.answered"
    MESSAGE_SENT = "message.sent"
    HELLO_SENT = "hello.sent"
    RESULT_TOLD = "result.told"
    QUESTION_ASKED = "question.asked"
    QUESTION_SENT = "question.sent"
    APPROVAL_ASKED = "approval.asked"
    REMINDER_SENT = "reminder.sent"
    BRIEF_SENT = "brief.sent"
    NOTIFICATION_SENT = "notification.sent"
    EMAIL_SENT = "email.sent"
    PUSH_SENT = "push.sent"
    PUSH_RECEIVED = "push.received"
    EVENT_RECEIVED = "event.received"
    PAYMENT_RECEIVED = "payment.received"
    TOOL_CALLED = "tool.called"
    REQUEST_MADE = "request.made"
    BROWSER_RAN = "browser.ran"
    INBOX_SCANNED = "inbox.scanned"
    PROFILE_WRITTEN = "profile.written"
    APP_LEARNED = "app.learned"
    MEMORIES_IMPORTED = "memories.imported"


#: Each kind in the words a reader is shown.
KIND_MEANINGS: dict[Kind, str] = {
    Kind.WORKFLOW_RAN: "a workflow's run",
    Kind.WORKFLOW_SKIPPED: "an app event a workflow's own rule chose not to run for",
    Kind.WORKFLOW_PLANNED: "GAIA writing a workflow's steps",
    Kind.TODO_RAN: "GAIA working on a tracked todo",
    Kind.TODO_SKIPPED: "an app event a tracked todo's own rule chose not to run for",
    Kind.WORK_RAN: "background work GAIA started from a chat",
    Kind.WORK_RESUMED: "work picked back up after the user did what GAIA asked",
    Kind.MESSAGE_ANSWERED: "a message the user sent, and whether GAIA answered it",
    Kind.MESSAGE_SENT: "a message GAIA sent, and whether the chat app showed it",
    Kind.HELLO_SENT: "GAIA's first hello in a newly linked chat app",
    Kind.RESULT_TOLD: "GAIA telling the user what its work found",
    Kind.QUESTION_ASKED: "something GAIA asked the user and is waiting on",
    Kind.QUESTION_SENT: "GAIA's questions going out to the user",
    Kind.APPROVAL_ASKED: "an action GAIA asked to be allowed, and what came of it",
    Kind.REMINDER_SENT: "a reminder coming due",
    Kind.BRIEF_SENT: "a daily or weekly brief",
    Kind.NOTIFICATION_SENT: "a notification on one channel",
    Kind.EMAIL_SENT: "an email from GAIA to the user",
    Kind.PUSH_SENT: "a push to the user's phones",
    Kind.PUSH_RECEIVED: "the phones confirming a push",
    Kind.EVENT_RECEIVED: "something that happened in a connected app, and what it set off",
    Kind.PAYMENT_RECEIVED: "a message from the payment provider about the user's plan",
    Kind.TOOL_CALLED: "a tool call that failed or was turned down; one that worked is only in its chat",
    Kind.REQUEST_MADE: "something the user did in GAIA's own app that failed or was refused",
    Kind.BROWSER_RAN: "a task in the live browser",
    Kind.INBOX_SCANNED: "GAIA reading the user's email to learn about them",
    Kind.PROFILE_WRITTEN: "GAIA writing what it knows about the user from their email",
    Kind.APP_LEARNED: "GAIA working out what to watch in a newly connected app",
    Kind.MEMORIES_IMPORTED: "GAIA reading in what another assistant remembered about the user",
}

#: Work with a rhythm of its own, whose silence means something; a chat simply ends.
REGULAR_KINDS = frozenset(
    {
        Kind.WORKFLOW_RAN,
        Kind.TODO_RAN,
        Kind.REMINDER_SENT,
        Kind.BRIEF_SENT,
        Kind.EVENT_RECEIVED,
        Kind.INBOX_SCANNED,
    }
)
#: Events that set nothing off, one by one or for one thing: many, and only worth their count once old.
SET_OFF_NOTHING = frozenset({Kind.EVENT_RECEIVED, Kind.WORKFLOW_SKIPPED, Kind.TODO_SKIPPED})
#: The results that leave the user without what they asked for.
PROBLEM_RESULTS = frozenset(
    {Result.UNCONFIRMED, Result.REFUSED, Result.FAILED, Result.DIED, Result.MISSED}
)
#: The transaction-local Postgres setting a write carries who and what caused it in.
TIMELINE_SETTING = "gaia.timeline"
#: The longest an error message is kept; the rest is cut.
TIMELINE_ERROR_MAX_CHARS = 500

TIMELINE_RETENTION = timedelta(days=90)
#: An app event that matched nothing is only worth its count after this.
UNMATCHED_EVENT_RETENTION = timedelta(days=2)
#: How far back the nightly fold looks past that: enough to catch up on missed nights, never the whole table.
UNMATCHED_FOLD_WINDOW = timedelta(days=7)
#: How long past its deadline an open entry waits before the sweep ends it.
TIMELINE_SWEEP_GRACE = timedelta(minutes=5)
#: How late a scheduled run may start before it reads as missed.
MISSED_AFTER = timedelta(minutes=15)

#: How long each kind of attempt may stay open before it is taken for dead.
RUN_MAY_TAKE_SECONDS = 3600
BRIEF_MAY_TAKE_SECONDS = 1800
PAYMENT_MAY_TAKE_SECONDS = 300
NOTIFICATION_MAY_TAKE_SECONDS = 300
#: The outbox retries an email for about four hours before it gives up.
EMAIL_MAY_TAKE_SECONDS = 5 * 3600
MESSAGE_MAY_TAKE_SECONDS = 900
REPLY_MAY_TAKE_SECONDS = 600
#: A piece of background work: its own job's limit, with room for one continuation.
WORK_MAY_TAKE_SECONDS = 3600

TIMELINE_SWEEP_BATCH = 500
TIMELINE_SWEEP_MINUTES = frozenset(range(2, 60, 5))
TIMELINE_FOLD_HOUR = 3

#: What a read returns: how far back by default, entries read, and lines shown.
TIMELINE_LOOKBACK = timedelta(days=1)
TIMELINE_READ_LIMIT = 300
TIMELINE_LINES = 12
#: This many different things with one cause and one fate read as one line.
TIMELINE_BATCH = 4
#: Open work is only worth a mention once it has run longer than most of it does.
TIMELINE_STUCK_AFTER = timedelta(minutes=15)
#: What went wrong is put in front of GAIA for this long, newest first.
TROUBLE_LOOKBACK = timedelta(days=2)
TROUBLE_LINES = 5
