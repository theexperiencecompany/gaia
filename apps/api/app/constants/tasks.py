"""The closed value sets of a task, its triggers, its watches and its runs."""

from datetime import timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Final


class Priority(StrEnum):
    """How much a task matters to the user."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class TaskAssignee(StrEnum):
    """Who does the task."""

    USER = "user"
    GAIA = "gaia"


class TaskOrigin(StrEnum):
    """What made the task."""

    APP = "app"
    CHAT = "chat"
    SYSTEM = "system"
    TEMPLATE = "template"


class TaskDelivery(StrEnum):
    """How a finished run's result reaches the user; a task that broke is always told."""

    #: Pushed as soon as the run finishes: the user's chat platform plus the
    #: in-app completion notification.
    NOW = "now"
    #: Held as a pending brief item for the user's next brief; nothing is pushed.
    BRIEF = "brief"
    #: Kept in the task's own chat; nothing is pushed.
    SILENT = "silent"


class TaskFlag(StrEnum):
    """What GAIA read about a mail thread's task."""

    ACTION_NEEDED = "action_needed"
    NEEDS_REPLY = "needs_reply"
    WAITING_FOR_REPLY = "waiting_for_reply"


class TaskState(StrEnum):
    """Where a task stands. Derived from its row, triggers and live run on every read, never stored."""

    OPEN = "open"
    RUNNING = "running"
    WAITING = "waiting"
    SCHEDULED = "scheduled"
    #: Repeats, or runs whenever its event happens.
    STANDING = "standing"
    #: Nothing starts it but the user pressing Run now.
    ON_DEMAND = "on_demand"
    PAUSED = "paused"
    DONE = "done"


class TaskNeed(StrEnum):
    """What a task needs from the user before it can go on."""

    APPROVAL = "approval"
    QUESTION = "question"
    #: A mail GAIA wrote goes out when the user says so.
    DRAFT = "draft"
    #: What GAIA made for the user is there to read. The task itself is done.
    READ = "read"
    CONNECT = "connect"
    RECONNECT = "reconnect"
    #: A watch cannot read its source.
    BLIND = "blind"
    #: The task it was to follow was deleted, so nothing will ever start it.
    BROKEN_LINK = "broken_link"
    #: A mail they said yes to reached nobody, and GAIA has no other address for it.
    UNDELIVERED = "undelivered"


class AskGroup(StrEnum):
    """What the user has to do about something that waits for them, as the page sorts it."""

    #: Say yes or no, or pick.
    DECIDE = "decide"
    #: Send what GAIA wrote in their name.
    REPLY = "reply"
    #: Sign in, connect, or put right what GAIA cannot reach.
    FIX = "fix"
    #: Write again to somebody who went quiet.
    FOLLOW_UP = "follow_up"
    #: Read what GAIA made for them.
    LOOK = "look"
    #: Say whether they still want what they never answered.
    MISSED = "missed"


class ResultKind(StrEnum):
    """What a finished task leaves the user with."""

    #: Something they asked to read or open. It waits for them under Needs you.
    READING = "reading"
    #: Something done for them.
    DEED = "deed"
    #: It was not needed any more, or there was nothing to find.
    NOTHING = "nothing"


#: What the user is asked of finished work, and how long it waits to be read before it is only a done task.
READ_QUESTION: Final[str] = "Take a look?"
READ_WITHIN: Final[timedelta] = timedelta(days=3)
#: The one line a run has for the user: what is ready, or why it did not work. It is asked for 90, so
#: one that says a little more is kept.
RUN_LINE_MAX_CHARS: Final[int] = 160

#: How long a mail the user said yes to is held back, for them to take it back.
SEND_HOLD: Final[timedelta] = timedelta(seconds=8)
#: The hours an ask is put off to, on the user's clock.
LATER_IN_THE_MORNING: Final = 9
LATER_IN_THE_EVENING: Final = 20
#: Nearer than this, tonight is now.
LATER_AT_LEAST: Final[timedelta] = timedelta(hours=1)
#: Further away than this it is a slip of the calendar.
LATER_AT_MOST: Final[timedelta] = timedelta(days=366)
#: How far apart the free times are that can be picked as an answer.
ASK_SLOTS_APART: Final[timedelta] = timedelta(minutes=30)
#: A day with more of them shows those on the full hour: past four rows on a phone nobody reads them.
ASK_SLOTS_A_DAY: Final[int] = 12
#: How long what a time is asked for can take: past a working day it is no longer a time but a day.
ASK_SHORTEST_MINUTES: Final[int] = 5
ASK_LONGEST_MINUTES: Final[int] = 600
#: Ready-made tasks offered to somebody who gave GAIA none yet.
IDEAS_SHOWN: Final[int] = 3
#: How long after a mail went out it is still known by its address when it comes back on another thread.
MAIL_COMES_BACK_WITHIN: Final[timedelta] = timedelta(days=7)
#: How long a link in a message opens what waits for the user, with no sign-in.
ASK_LINK_LIFE: Final[timedelta] = timedelta(days=3)
#: The most calls a task asks a yes to at once: made one after the other, they fit in one job of a worker.
TASK_APPROVALS_AT_ONCE: Final[int] = 500


#: Why a run did not work, where code knows it; {app} is an app by its name.
DIDNT_ANSWER: Final[str] = "{app} didn't answer."
SIGNED_OUT: Final[str] = "{app} is signed out."
TOOK_TOO_LONG: Final[str] = "It took too long, so I stopped it."
CUT_OFF: Final[str] = "It was cut off before it finished."
GOT_STUCK: Final[str] = "I got stuck and stopped."
NO_SUCH_ADDRESS: Final[str] = "The address doesn't exist."
#: How a run ends that did what it was allowed to and has no AI usage left for the rest.
ALLOWED_IS_DONE: Final[str] = "Done, as you said. The rest waits until your AI usage is back"
#: What a task waits for once it was answered and no AI usage is left to go on with, read after "Waiting for".
USAGE_TO_BE_BACK: Final[str] = "your AI usage to be back"


class AfterFailure(StrEnum):
    """What GAIA does by itself about a run that did not work."""

    #: The same work again, at a time.
    TRIES_AGAIN = "tries_again"
    #: Its own next time comes round.
    COMES_ROUND = "comes_round"
    #: What starts it happens again; nobody knows when.
    WHEN_IT_HAPPENS = "when_it_happens"
    #: Nothing, until the user does something.
    STOPPED = "stopped"


class MailTrouble(StrEnum):
    """Why a mail the user said yes to did not reach anybody."""

    NO_SUCH_ADDRESS = "no_such_address"
    INBOX_FULL = "inbox_full"
    #: Their mail server would not take it.
    TURNED_AWAY = "turned_away"
    TOO_LARGE = "too_large"
    #: Gmail sends no more for them today.
    LIMIT = "limit"
    SIGNED_OUT = "signed_out"
    #: The draft was changed after the user said yes to it.
    CHANGED = "changed"
    #: Gmail never said whether it went out.
    UNSURE = "unsure"


class MailFate(StrEnum):
    """What became of a mail the user said yes to, as far as anybody knows."""

    WENT_OUT = "went_out"
    #: It went out and came back.
    RETURNED = "returned"
    #: It never went out.
    REFUSED = "refused"
    #: Gmail never said.
    UNSURE = "unsure"


class TriggerKind(StrEnum):
    """What can start or wake a task; each kind reads its own columns of task_triggers."""

    #: Once, at run_at.
    AT = "at"
    #: On a cron.
    SCHEDULE = "schedule"
    #: A connected app's event.
    EVENT = "event"
    #: A request to the task's own URL.
    WEBHOOK = "webhook"
    #: A value GAIA keeps reading until it changes the way the user asked.
    WATCH = "watch"
    #: Another task finishing.
    TASK = "task"


#: The kinds whose fires arrive from outside as events, and wait in task_events for a run.
EVENT_KINDS: Final = frozenset({TriggerKind.EVENT, TriggerKind.WEBHOOK, TriggerKind.TASK})


class TriggerSetter(StrEnum):
    """Who set a trigger: the user's is the task's When, GAIA's is what it is waiting for."""

    USER = "user"
    GAIA = "gaia"


class TriggerStatus(StrEnum):
    ACTIVE = "active"
    #: The app behind it lost its connection; it resumes when that is back.
    PAUSED = "paused"
    #: It fired its last time, or its last day passed.
    ENDED = "ended"


class WatchTemplate(StrEnum):
    """The shape of change a watch looks for."""

    #: A number passes a limit.
    THRESHOLD = "threshold"
    #: A state becomes the one asked for.
    STATE = "state"
    #: Something new appears in a list.
    NEW_ITEMS = "new_items"
    #: Nobody answered by a deadline.
    REPLY_BY = "reply_by"
    #: A site stops answering.
    UPTIME = "uptime"
    #: Nothing code can read: GAIA looks for it itself, once a day.
    OPEN = "open"


class WatchRung(StrEnum):
    """How GAIA reads a watched value, cheapest first."""

    CONNECTOR = "connector"
    API = "api"
    FEED = "feed"
    PAGE = "page"
    BROWSER = "browser"
    AGENT = "agent"


class BlindReason(StrEnum):
    """Why a watch cannot read its source."""

    SIGNED_OUT = "signed_out"
    BLOCKED = "blocked"
    #: It answers, but what was watched is not there any more, or can't be told.
    PAGE_CHANGED = "page_changed"
    #: It does not answer, or answers with an error of its own.
    UNREACHABLE = "unreachable"


class WebhookSigning(StrEnum):
    """How a webhook's requests are checked."""

    NONE = "none"
    SECRET = "secret"  # nosec B105 -- a way of signing, not a credential
    STRIPE = "stripe"
    GITHUB = "github"


class TaskDocumentKind(StrEnum):
    """GAIA's own files about a task."""

    CANVAS = "canvas"
    ACTIVITY = "activity"
    LOG = "log"


class RunCause(StrEnum):
    """What started a run."""

    MANUAL = "manual"
    SCHEDULE = "schedule"
    EVENT = "event"
    WEBHOOK = "webhook"
    WATCH = "watch"
    TASK = "task"
    #: The answer, connection or approval a run was waiting for.
    RESUME = "resume"


#: Tells open pages to read the user's tasks again.
TASKS_CHANGED_EVENT: Final = "tasks.changed"

#: A title's longest length; a longer one moves whole into the body.
TASK_TITLE_MAX_CHARS: Final = 200
TASK_BODY_MAX_CHARS: Final = 20_000
#: A longer offer is not the one line it was asked for, and is dropped.
TASK_OFFER_MAX_CHARS: Final = 140
TASK_CHECKLIST_MAX: Final = 100
TASK_TRIGGERS_MAX: Final = 10
#: The most open tasks one page holds: well past the busiest account (587 in December 2026).
TASK_OPEN_MAX: Final = 2000
#: How many tasks one tool call may make, change or finish.
TASKS_PER_CALL_MAX: Final = 25
#: Page size of finished tasks and of a task's runs.
TASK_DONE_PAGE_SIZE: Final = 200
TASK_RUNS_PAGE_SIZE: Final = 20

#: How long Snooze puts off a reminder that rang.
REMINDER_SNOOZE: Final = timedelta(hours=1)
#: How long an ignored reminder waits for its one follow-up.
REMINDER_FOLLOW_UP_AFTER: Final = timedelta(hours=3)
#: How much of what the user said since a reminder rang the follow-up reads.
REMINDER_REPLIES_READ: Final = 10
#: Triggers and retries one tick of the scheduler starts.
TASK_START_BATCH: Final = 200
#: The seconds of each minute at which due reminders ring and due tasks start.
TASK_START_SECONDS: Final = (0, 10, 20, 30, 40, 50)
#: Events wait for this much quiet, but never longer than the cap after the first of them.
EVENT_QUIET: Final = timedelta(minutes=1)
EVENT_QUIET_CAP: Final = timedelta(minutes=15)
#: The most events one run reads; the rest go to the run after it.
TASK_RUN_EVENTS_MAX: Final = 50
#: How long after a failed attempt the next one starts, one entry an attempt.
TASK_RETRY_AFTER: Final = (timedelta(hours=1), timedelta(hours=4))
#: How often what would run for an account waiting to be erased is tried again, in case it is restored.
OWNER_LEAVING_RECHECK: Final = timedelta(days=1)
#: How many runs may fail over one event before it is let go.
TASK_EVENT_TRIES: Final = 1 + len(TASK_RETRY_AFTER)
#: How long a run may go without a sign of life, and how often it gives one.
TASK_RUN_LEASE: Final = timedelta(minutes=5)
TASK_RUN_HEARTBEAT: Final = timedelta(minutes=1)
#: How long a started run may wait for a worker before it counts as lost.
TASK_RUN_PICKUP: Final = timedelta(hours=1)

#: The worker job that runs one run, and its id, so a run handed over twice is one job.
EXECUTE_TASK_RUN: Final = "execute_task_run"
TASK_RUN_JOB_ID: Final = "task_run:{run_id}"

#: The worker job that writes a task's playbook once a run has closed.
LEARN_PLAYBOOK: Final = "learn_playbook"
LEARN_PLAYBOOK_JOB_ID: Final = "learn_playbook:{run_id}"

#: A run's step-by-step record; its summary stays for good.
TASK_RUN_TRACE_RETENTION: Final = timedelta(days=90)
#: A handled event's key, kept only to turn a repeat delivery away.
TASK_EVENT_RETENTION: Final = timedelta(days=30)
#: Continues a run that went past its time slot, in a job of its own.
CONTINUE_TASK_RUN: Final = "continue_task_run"
#: How long a run waits when the task's chat is busy with something else.
TASK_CHAT_BUSY_WAIT: Final = timedelta(minutes=5)
#: How much of a run's report its row keeps.
TASK_RUN_SUMMARY_MAX_CHARS: Final = 2000
#: How many past runs' outcomes the message about a run is written with.
TASK_RUN_HISTORY: Final = 5
#: How long a run may keep going across jobs while its chat stays busy.
TASK_RUN_LONGEST: Final = timedelta(hours=6)
#: Offers an app's event to the tasks that listen for it, and how often it is tried.
HEAR_APP_EVENT: Final = "hear_app_event"
HEAR_APP_EVENT_TRIES: Final = 4
HEAR_APP_EVENT_RETRY: Final = timedelta(seconds=30)
#: Sorts the mail that came to a user within the last hour.
SORT_INBOX: Final = "sort_inbox"
#: The longest a weekly repeat may skip: once a year.
EVERY_WEEKS_MAX: Final = 52
#: Books what a change the user asks for in one text costs.
REWRITE_LABEL: Final = "task_rewrite"
#: Books what an answer to a question about a result or an ask costs.
FROM_WHAT_IT_HAS_LABEL: Final = "task_from_what_it_has"
#: The largest request a task's own link accepts, and how many a minute.
WEBHOOK_BODY_MAX_BYTES: Final = 256 * 1024
WEBHOOK_RATE_LIMIT: Final = "120/minute"
#: How old a Stripe signature may be before it counts as replayed.
STRIPE_SIGNATURE_MAX_AGE: Final = timedelta(minutes=5)
#: The rungs code reads by itself; on the last one every check is GAIA looking, once a day at most.
CODE_RUNGS: Final = frozenset(set(WatchRung) - {WatchRung.AGENT})
#: The fastest each rung may be read, in minutes.
WATCH_FLOOR_MINUTES: Final = MappingProxyType(
    {
        WatchRung.API: 1,
        WatchRung.FEED: 1,
        WatchRung.PAGE: 15,
        WatchRung.CONNECTOR: 15,
        # A browser draws at most two pages at once, for everyone.
        WatchRung.BROWSER: 120,
        WatchRung.AGENT: 1440,
    }
)
WATCH_SLOWEST_MINUTES: Final = 7 * 1440
#: How often a page read as its server sends it is held against what a browser shows of it.
WATCH_DRAWN_EVERY: Final = timedelta(days=1)
#: A look costs next to nothing and what comes and goes between two is never seen, so GAIA itself picks no slower.
WATCH_UNHURRIED_MINUTES: Final = 60
#: A site's uptime is worth asking every minute, whatever serves it.
UPTIME_FLOOR_MINUTES: Final = 1
#: The fastest one search is made again, and how many of its results are read.
WATCH_SEARCH_FLOOR_MINUTES: Final = 180
WATCH_SEARCH_RESULTS: Final = 20
#: How far past its lead the work a task starts early is looked for, so a late tick misses none.
RUN_AHEAD_WINDOW: Final = timedelta(hours=1)
#: A source out of sight this long shows on the task's page.
WATCH_BLIND_GRACE: Final = timedelta(hours=1)
#: How long past its next look a watch may go unproven before the user is told GAIA can't see it.
WATCH_PATIENCE: Final = timedelta(hours=3)
#: How long a watch nobody looked at in time gets to be looked at before its user is told of that.
WATCH_CATCH_UP: Final = timedelta(minutes=10)
#: A site that comes and goes is told of less often: each loss within a week doubles the wait, up to this.
WATCH_PATIENCE_MOST: Final = timedelta(days=1)
WATCH_LOSSES_COUNT_FOR: Final = timedelta(days=7)
#: A site is down when it has not answered for this long: one missed request is not an outage.
UPTIME_PATIENCE: Final = timedelta(minutes=2)
#: How soon a look that could not tell is made again, doubling up to the longest wait.
WATCH_RETRY_FIRST: Final = timedelta(minutes=5)
WATCH_RETRY_MOST: Final = timedelta(hours=3)
#: How long a check may take before another worker may make it instead.
WATCH_LEASE: Final = timedelta(minutes=5)
#: Checks taken up at a time, how many run at once, and how long one round goes on taking more.
WATCH_BATCH: Final = 200
WATCHES_AT_ONCE: Final = 20
WATCH_ROUND_SECONDS: Final = 50
#: How long and how large one read may be. A larger answer is refused, never cut.
WATCH_READ_SECONDS: Final = 25
WATCH_READ_MAX_BYTES: Final = 8 * 1024 * 1024

#: Nobody acted on a task for this long and nothing will start it: GAIA asks whether it is still wanted.
TIDY_AFTER: Final = timedelta(days=14)
#: When it asks, on the user's clock, and closes what it asked about the time before: Sundays at ten.
TIDY_DAY: Final = 6
TIDY_HOUR: Final = 10
TIDY_EVERY: Final = timedelta(days=7)
#: Twice an hour, for the places whose clocks are half an hour off; each user's tasks are looked at once.
TIDY_CLOCK_MINUTE: Final = frozenset({5, 35})
#: How long what GAIA closed stays on the page, to be reopened with one press.
LET_GO_SHOWN_FOR: Final = timedelta(days=7)
#: One the user keeps is not asked about again for this long.
TIDY_KEPT_FOR: Final = timedelta(days=60)
#: How many the message names before the rest become a number.
TIDY_NAMED: Final = 3

#: The ARQ task that resumes what a dead sign-in paused, queued by every integration connect.
RESUME_PAUSED_WORK_TASK: Final = "resume_paused_work"
#: What send_notification tells a task's run: its delivery setting, not the run, picks where results go.
TASK_RESULT_ROUTED_BY_DELIVERY: Final = (
    "A task's run never sends its own notifications: its result reaches the user through the "
    "task's delivery setting (now, brief or silent, and the channel it names). Put the update "
    "in your result. If the user wants results somewhere else, that is a change to the task's "
    "delivery."
)
