"""
Todo Constants.

Constants for todo service operations.
"""

from datetime import timedelta
from enum import StrEnum
import re
from typing import Final

from app.constants.chat import MAX_MESSAGE_LENGTH
from app.constants.waits import QUESTION_ANSWERED_TRIGGER, WAIT_MET_TRIGGER

ONBOARDING_TODO_LIMIT = 3

# Matches no project, so a user with no inbox yet counts 0 inbox todos.
NO_INBOX_PROJECT_ID: Final[str] = "no_inbox_found"

# Label marking a todo seeded during onboarding — used to fetch and to purge them.
ONBOARDING_LABEL: Final[str] = "onboarding"

# Label that marks a todo as "tracked" — GAIA's institutional-memory layer.
# Kept here (not in tracked_todo_service) so the VFS sync glue can import it
# without creating a circular dependency.
GAIA_TRACKED_LABEL: Final[str] = "gaia-tracked"

# How many characters an unknown todo id may differ from a real one and still be
# offered as the one meant: a model copying sibling ObjectIds swaps one or two.
MAX_MISCOPIED_ID_CHARS: Final[int] = 4

# Label added by the worker when a tracked todo exhausts its retry budget — the
# execution path skips todos carrying it until the user manually resets.
FAILED_LABEL: Final[str] = "failed"

# Label added by the maintenance sweep to an overdue todo with no scheduled
# follow-up, so the UI can surface it for attention.
NEEDS_FOLLOW_UP_LABEL: Final[str] = "needs-follow-up"

# Labels meaning "this todo is waiting on something outside GAIA". The sweep
# reads them to judge whether an overdue todo is genuinely stuck, and
# trigger-subscription paths set/clear them, so they live here, not a consumer.
WAITING_FOR_REPLY_LABEL: Final[str] = "waiting-for-reply"
# A thread todo's other state: the user owes the reply. Not blocking, the next move is theirs.
NEEDS_REPLY_LABEL: Final[str] = "needs-reply"
# A thread todo the user must act on outside the thread (pay, secure, renew); nobody awaits a reply.
ACTION_NEEDED_LABEL: Final[str] = "action-needed"
WAITING_FOR_APPROVAL_LABEL: Final[str] = "waiting-for-approval"
#: A mail-thread todo with no reply owed or awaited expires this long after the thread's last email.
THREAD_QUIET_DAYS: Final[int] = 7
#: The completion summary of a mail thread that expired: closed by housekeeping, never done.
THREAD_EXPIRED_SUMMARY: Final[str] = (
    "Expired: a week with no new email and no reply owed or awaited"
)
BLOCKING_LABEL: Final[str] = "blocked"

BLOCKING_LABELS: Final[frozenset[str]] = frozenset(
    {WAITING_FOR_REPLY_LABEL, WAITING_FOR_APPROVAL_LABEL, BLOCKING_LABEL}
)
# Labels meaning the next move is the user's: a reply they owe, an action, an approval, a blocker.
# A thread waiting on someone else's reply is not one of them.
NEEDS_USER_LABELS: Final[frozenset[str]] = frozenset(
    {NEEDS_REPLY_LABEL, ACTION_NEEDED_LABEL, WAITING_FOR_APPROVAL_LABEL, BLOCKING_LABEL}
)


class WaitingOn(StrEnum):
    """What an open, non-recurring tracked todo is waiting for until its next check."""

    TIME = "time"
    EVENT = "event"
    SUB_TODOS = "sub_todos"
    UNPLANNED = "unplanned"


class TodoCompleter(StrEnum):
    """Who closed a todo, so a recap credits each completion to whoever finished it."""

    #: The user marked it done: in the app, or by asking GAIA in chat.
    USER = "user"
    #: GAIA finished its own tracked work.
    GAIA = "gaia"
    #: An event the todo watched fired and closed it.
    TRIGGER = "trigger"
    #: Housekeeping closed it: it expired, or its parent closed while it was being created.
    SYSTEM = "system"


# A next check given as a duration from now ("30m", "4h", "3d", "1w").
NEXT_CHECK_DURATION: Final[re.Pattern[str]] = re.compile(r"(\d+)\s*([mhdw])")
NEXT_CHECK_DURATION_UNITS: Final[dict[str, timedelta]] = {
    "m": timedelta(minutes=1),
    "h": timedelta(hours=1),
    "d": timedelta(days=1),
    "w": timedelta(weeks=1),
}
# How the agent may write a future time, told back whenever it gives one GAIA cannot use.
FUTURE_TIME_FORMAT_HINT: Final[str] = (
    "Pass an ISO datetime with offset, or a duration like '4h', '3d', '1w'."
)


class WakeReason(StrEnum):
    """Why a scheduled run of a non-recurring tracked todo woke, read off its open state."""

    SCHEDULED_CHECK = "scheduled_check"
    BACKUP_CHECK = "backup_check"
    SUB_TODO_CHECK = "sub_todo_check"
    PLAN_IT = "plan_it"


# How far out a next check may be set, so a todo can't be silenced with a far date.
# A todo may live for months; it looks again at least this often.
MAX_NEXT_CHECK_AHEAD: Final[timedelta] = timedelta(days=14)
# When a run ends with no next step even after being sent back, code sets one this far out.
OPEN_STATE_REPAIR_CHECK: Final[timedelta] = timedelta(days=1)
# Spread of a check time code picks for many todos at once (a park, a cost-wall reset),
# so todos given it in the same minute don't all fire in one minute again.
CODE_SET_CHECK_SPREAD: Final[timedelta] = timedelta(hours=1)
# How soon a parent waiting on its sub-todos runs after one of them completes.
SUB_TODO_PARENT_WAKE_DELAY: Final[timedelta] = timedelta(seconds=30)

# How much of activity.md (from the end) a scheduled run sees in its prompt:
# enough for the recent trail, bounded so a long-lived recurring todo does not
# grow the prompt without limit. Older entries stay readable via the file.
ACTIVITY_PROMPT_TAIL_CHARS: Final[int] = 4_000

# How much of canvas.md a prompt carries, head and tail kept, middle trimmed. An
# uncapped canvas pushed a tracked todo's run past MAX_MESSAGE_LENGTH and failed
# it on every retry; two fifths of that cap leaves room for the rest of the prompt.
CANVAS_PROMPT_MAX_CHARS: Final[int] = MAX_MESSAGE_LENGTH * 2 // 5
# Most of a triggered run's event data inlined in its prompt; the run can fetch the source.
TRIGGER_EVENTS_PROMPT_MAX_CHARS: Final[int] = MAX_MESSAGE_LENGTH // 5

# Tracked-todo recurrence shortcuts. Intervals step from now (drift is fine);
# anchored steps keep the first fire's wall-clock time.
TODO_INTERVAL_RECURRENCES: Final[dict[str, timedelta]] = {
    "every_4h": timedelta(hours=4),
    "every_1h": timedelta(hours=1),
}
TODO_ANCHORED_RECURRENCES: Final[dict[str, timedelta]] = {
    "daily": timedelta(days=1),
    "weekly": timedelta(weeks=1),
}
TODO_RECURRENCE_SHORTCUTS: Final[frozenset[str]] = frozenset(
    TODO_INTERVAL_RECURRENCES.keys() | TODO_ANCHORED_RECURRENCES.keys()
)

# The ARQ task that runs a tracked todo; also the prefix of its per-occurrence job id.
EXECUTE_TRACKED_TODO_TASK: Final[str] = "execute_tracked_todo"

# Ends a trigger subscription at its expires_at, which never changes once stored.
EXPIRE_TRIGGER_SUBSCRIPTION_TASK: Final[str] = "expire_trigger_subscription"
TRIGGER_EXPIRY_JOB_ID: Final[str] = "trigger_expiry:{subscription_id}"
# The safety net re-arms an expiry its job never ran (lost in Redis, or failed); the grace
# keeps it off a deadline whose own job is still due to run.
TRIGGER_EXPIRY_SWEEP_GRACE: Final[timedelta] = timedelta(minutes=5)
TRIGGER_EXPIRY_SWEEP_LIMIT: Final[int] = 100
# The run of a todo whose watch expired unmet; one per subscription, however often the job retries.
TRIGGER_EXPIRY_RUN_JOB_ID: Final[str] = "trigger_expiry_run:{subscription_id}"
# The trigger name of that run's synthetic origin; gaia_ so it can never be a real slug.
SUBSCRIPTION_EXPIRED_TRIGGER: Final[str] = "gaia_subscription_expired"
# Wakes GAIA writes itself, not an outside event: a met wait, or a watch that expired unmet.
GAIA_WAKE_TRIGGERS: Final = frozenset(
    {WAIT_MET_TRIGGER, QUESTION_ANSWERED_TRIGGER, SUBSCRIPTION_EXPIRED_TRIGGER}
)

# How far past its stored scheduled_at an unstamped fire (queued before jobs
# carried their occurrence) may land and still run; outside it, it is dropped.
TODO_SCHEDULE_FIRE_GRACE: Final[timedelta] = timedelta(minutes=2)
# How long a one-time run that came due on a paused account waits before it checks again.
PAUSED_RUN_RECHECK: Final[timedelta] = timedelta(days=1)
# How long a todo paused for its subscription keeps the trigger events that reached it.
PAUSED_TRIGGER_HOLD_TTL: Final[timedelta] = timedelta(days=30)

# How much of a run's final report is kept in its activity.md entry.
RUN_SUMMARY_ACTIVITY_CHARS: Final[int] = 200

# The durable job that finishes a run's delivery when the todo store failed it
# in-process; keyed by the run and its undone step, so each has one job at a time.
TODO_RUN_FINISH_TASK: Final[str] = "finish_tracked_todo_run"
# The job that continues a tracked todo run that ran past its time slot, then delivers it.
CONTINUE_TRACKED_TODO_TASK: Final[str] = "continue_tracked_todo"
TODO_RUN_FINISH_JOB_PREFIX: Final[str] = "todo-run-finish:"
# 1+2+4+8+16 minutes across six tries: a Postgres outage that long is an incident.
TODO_RUN_FINISH_RETRY_DELAY: Final[timedelta] = timedelta(minutes=1)
TODO_RUN_FINISH_MAX_TRIES: Final[int] = 6


class TodoRunFinishFailure(StrEnum):
    """What of a finished run's delivery was still undone when its durable job gave up."""

    NOT_DELIVERED = "todo_run_result_not_delivered"
    NOT_RECORDED = "todo_run_result_not_recorded"


class TodoRunDeliveryOutcome(StrEnum):
    """What happened to a tracked todo run's result, for activity.md and analytics."""

    DELIVERED = "delivered"
    UNDELIVERED = "undelivered"
    SILENCED = "silenced"
    NOTHING_TO_REPORT = "nothing_to_report"
    NOTIFY_OFF = "notify_off"
    NARRATION_FAILED = "narration_failed"
    HELD_FOR_BRIEF = "held_for_brief"
    #: The run waits on the user's answer: its question went to them on its own.
    ASKED = "asked"


class TodoWakeKind(StrEnum):
    """What woke a tracked todo's run: its schedule, a watched event, an approval, or a watch ending unmet."""

    SCHEDULE = "schedule"
    TRIGGER = "trigger"
    APPROVAL = "approval"
    WATCH_EXPIRED = "watch_expired"


class TodoActivityEvent(StrEnum):
    """A lifecycle event code records in a tracked todo's activity.md, as "[event] key=value"."""

    CREATED = "created"
    SCHEDULED = "scheduled"
    SCHEDULE_CLEARED = "schedule_cleared"
    RECURRENCE_CHANGED = "recurrence_changed"
    DELIVERY_CHANGED = "delivery_changed"
    EXPIRY_CHANGED = "expiry_changed"
    DUE_DATE_CHANGED = "due_date_changed"
    WATCH_ADDED = "watch_added"
    WATCH_REMOVED = "watch_removed"
    WATCH_PAUSED = "watch_paused"
    WATCH_RESUMED = "watch_resumed"
    TRIGGER_FIRED = "trigger_fired"
    TRIGGER_ACTION_FAILED = "trigger_action_failed"
    SUB_TODO_COMPLETED = "sub_todo_completed"
    RUN_STARTED = "run_started"
    RUN_FINISHED = "run_finished"
    RUN_FAILED = "run_failed"
    RUN_SKIPPED = "run_skipped"
    RUN_CANCELLED = "run_cancelled"
    RETRY_SCHEDULED = "retry_scheduled"
    MARKED_FAILED = "marked_failed"
    OCCURRENCE_GIVEN_UP = "occurrence_given_up"
    APPROVAL_GRANTED = "approval_granted"
    APPROVAL_DENIED = "approval_denied"
    MAINTENANCE = "maintenance"
    WAITING_CHANGED = "waiting_changed"
    OPEN_STATE_REPAIRED = "open_state_repaired"
    SANDBOX_EVENT = "sandbox_event"
    COMPLETED = "completed"
    REOPENED = "reopened"


class RunSkipReason(StrEnum):
    """Why a tracked todo's run did not happen, as its activity entry records it."""

    #: A watched event came while a run was going, and could not be held for later.
    RUN_IN_PROGRESS = "run_in_progress"
    APP_NOT_CONNECTED = "app_not_connected"
    WAITING_ON_ANSWER = "waiting_on_answer"
    USAGE_LIMIT = "usage_limit"
    EXPIRED = "expired"
    #: A fire left over from an earlier schedule.
    STALE_OCCURRENCE = "stale_occurrence"
    #: Another run holds the todo's chat.
    CHAT_BUSY = "chat_busy"
    SUBSCRIPTION_LAPSED = "subscription_lapsed"
    USER_DORMANT = "user_dormant"
    #: An approved run that could not be picked back up.
    RESUME_DROPPED = "resume_dropped"


class ActivityActor(StrEnum):
    """Who made a change a tracked todo's activity.md records."""

    USER = "user"
    GAIA = "gaia"
    #: GAIA keeping the Inbox desk set up and ahead of the daily brief.
    INBOX_DESK = "inbox_desk"


# What a reopen starts again from zero, as on a new todo: its retries.
REOPEN_RESET_COUNTERS: Final[tuple[str, ...]] = ("gaia_retry_count",)

# What a create sets on a todo it reopens even when left out, as a new todo starts without them.
REOPEN_CLEARED_SCHEDULE_FIELDS: Final[tuple[str, ...]] = (
    "scheduled_at",
    "recurrence",
    "due_date",
    "expires_at",
    "waiting_on",
)


# The sections every canvas.md carries exactly once, in this order. Activity
# (dated "### YYYY-MM-DD" entries, any run log) belongs in activity.md, never here.
CANVAS_STANDING_RULES_SECTION: Final[str] = "Standing rules"
CANVAS_KEY_DETAILS_SECTION: Final[str] = "Key Details"
# What makes the todo done, and where the proof will show up: what every run checks against.
CANVAS_DONE_WHEN_SECTION: Final[str] = "Done when"
CANVAS_EVIDENCE_SECTION: Final[str] = "Evidence"
CANVAS_CURRENT_STATE_SECTION: Final[str] = "Current State"
CANVAS_LEARNINGS_SECTION: Final[str] = "Learnings"
CANVAS_SECTIONS: Final[tuple[str, ...]] = (
    CANVAS_STANDING_RULES_SECTION,
    CANVAS_DONE_WHEN_SECTION,
    CANVAS_EVIDENCE_SECTION,
    CANVAS_KEY_DETAILS_SECTION,
    CANVAS_CURRENT_STATE_SECTION,
    "Context",
    CANVAS_LEARNINGS_SECTION,
)
# The Inbox desk's canvas section from before observations.md; its run moves it there.
CANVAS_OBSERVATIONS_SECTION: Final[str] = "Observations"

# Most a Standing rules section may hold. Every prompt carries it whole, never
# trimmed, so a canvas write that grows it past this is refused instead.
STANDING_RULES_MAX_CHARS: Final[int] = 2_000

# observations.md: one block per pattern, its evidence kept across runs.
OBSERVATIONS_SENDERS_SECTION: Final[str] = "Senders"
OBSERVATIONS_RECURRING_SECTION: Final[str] = "Recurring"
OBSERVATIONS_PEOPLE_SECTION: Final[str] = "People"
OBSERVATION_CONCLUSION: Final[str] = "conclusion"
OBSERVATION_CONFIDENCE: Final[str] = "confidence"
OBSERVATION_FIRST_SEEN: Final[str] = "first seen"
OBSERVATION_LAST_SEEN: Final[str] = "last seen"
OBSERVATION_DAILY_COUNTS: Final[str] = "daily counts"
OBSERVATION_EARLIER: Final[str] = "earlier"
# When the desk last suggested a Gmail change from this pattern; it never suggests it twice.
OBSERVATION_SUGGESTED: Final[str] = "suggested"
# Days of per-day counts an entry keeps; older days fold into its "earlier" average.
OBSERVATION_DAILY_COUNT_DAYS: Final[int] = 14
# Messages from one sender in a run before it gets an entry: a one-off is not a pattern.
OBSERVATION_MIN_MESSAGES: Final[int] = 3
# Most observations.md may hold; a write past it is refused.
OBSERVATIONS_MAX_CHARS: Final[int] = 12_000
# Most of observations.md a run prompt carries; past it, the conclusions alone.
OBSERVATIONS_PROMPT_MAX_CHARS: Final[int] = 6_000
# Most of a todo's Key Details its delivery decision reads.
DELIVERY_KEY_DETAILS_MAX_CHARS: Final[int] = 1500
# Earlier runs' delivery outcomes shown to comms when it decides whether to message.
DELIVERY_RUN_HISTORY_LINES: Final[int] = 3

# How many referenced todos a run reads Learnings from.
REFERENCED_TODOS_PROMPT_LIMIT: Final[int] = 5

# Top-level tracked todos in every agent's ACTIVE TRACKED TODOS block; sub-todos fold into a count.
ACTIVE_TRACKED_SUMMARY_LIMIT: Final[int] = 15

# Open sub-todos a parent's run reads, and how much of each one's Current State.
SUB_TODOS_PROMPT_LIMIT: Final[int] = 50
SUB_TODO_STATE_EXCERPT_CHARS: Final[int] = 300

# How much of an existing todo's Current State a refused duplicate create shows.
EXISTING_TODO_STATE_EXCERPT_CHARS: Final[int] = 400

# Most todos list_tracked_todos returns, filtered or not; the freshest win.
LIST_TRACKED_TODOS_LIMIT: Final[int] = 50

# Where a ping meets follow-through: one rule, read by comms, the executor and the manual.
PING_WITH_FOLLOW_THROUGH_RULE: Final[str] = (
    "A ping that GAIA must also see through is ONE tracked todo whose first run gives the "
    "ping: never a reminder beside it, and never the reminder alone."
)


# The standing todo that reads each newly connected app account and keeps what it learns as memories.
APP_LEARNER_TITLE: Final[str] = "Learn from your connected apps"
# The app learner's ref id: a user has one learner, so the id names no outside object.
APP_LEARNER_REF_ID: Final[str] = "connected_apps"
# The worker job an app connect queues to make sure the learner exists, watches and hears it.
PROVISION_APP_LEARNER_TASK: Final[str] = "provision_app_learner"
# The payload fields that name one app account across sign-ins, so its repeats are held off.
# GAIA's account id, not the name: two accounts of one app can share a name.
APP_LEARNER_ACCOUNT_FIELDS: Final[tuple[str, ...]] = ("integration_id", "gaia_account_id")
# One account connecting again within this is not learned again.
APP_LEARNER_REPEAT_COOLDOWN: Final[timedelta] = timedelta(days=5)
# Connects this close together ride one run.
APP_LEARNER_EVENT_WINDOW: Final[timedelta] = timedelta(minutes=5)
# How far back an account's first read goes.
APP_LEARNER_FIRST_WINDOW: Final[timedelta] = timedelta(days=90)
# Records a pattern must rest on before it is kept.
APP_LEARNER_MIN_EVIDENCE: Final[int] = 3
# Records a suggested rule must rest on: it changes what GAIA does, so it needs more than a fact.
APP_LEARNER_SUGGESTION_MIN_EVIDENCE: Final[int] = 10
# Records one account's pass reads at most, newest first.
APP_LEARNER_MAX_RECORDS: Final[int] = 500
# Suffixes an account's learned-through line when its facts could not all be saved, so the
# next run re-reads it: a line only says how far it got, so a failure must be written down.
APP_LEARNER_RETRY_MARKER: Final[str] = "retry pending"

# GAIA's nightly look back over its own day: hidden from the user, one per user.
DAY_REVIEW_TITLE: Final[str] = "Day review"
DAY_REVIEW_REF_ID: Final[str] = "own_day"
# 03:00 on the user's clock: their day is over, and the morning brief has not started.
DAY_REVIEW_RECURRENCE: Final[str] = "0 3 * * *"
PROVISION_DAY_REVIEW_TASK: Final[str] = "provision_day_review"
WAKE_CHAT_TOOL: Final[str] = "wake_chat"
WAKE_REVIEWED_CHAT_TASK: Final[str] = "wake_reviewed_chat"
# Chats one night's review may wake.
DAY_REVIEW_MAX_WAKES: Final[int] = 2
# The chats tonight's review woke; it outlives the run and its retries, and is gone by the next night.
DAY_REVIEW_NIGHT_KEY: Final[str] = "day_review:night:{user_id}"
DAY_REVIEW_NIGHT_TTL_SECONDS: Final[int] = 12 * 3600
# Where a chat's log ended when it was last woken: only the user writing after that opens it again.
DAY_REVIEW_WOKEN_KEY: Final[str] = "day_review:woken:{conversation_id}"
DAY_REVIEW_WOKEN_TTL_SECONDS: Final[int] = 30 * 86_400

# The one tracked todo per user that triages mail and owns its threads; its daily findings go into the morning brief.
INBOX_DESK_TITLE: Final[str] = "Inbox desk"
# How long before the user's daily brief the desk sweeps every day, so its report is waiting when the brief runs.
INBOX_DESK_LEAD_HOURS: Final[int] = 1
PROVISION_INBOX_DESK_TASK: Final[str] = "provision_inbox_desk"
# Automated senders the desk's fetch leaves out: GitHub and other
# notifications land in Primary, and this cut a live 24h window from 224 messages to 10 people.
INBOX_DESK_AUTOMATED_SENDERS: Final[tuple[str, ...]] = (
    "noreply",
    "no-reply",
    "notifications",
    "notification",
    "mailer-daemon",
    "donotreply",
)
# Every inbox tab but Promotions and Social, minus automated senders: group-delivered
# work threads land in Forums, which a Primary-only fetch never read.
INBOX_DESK_MAIL_FILTER: Final[str] = "in:inbox -category:promotions -category:social " + " ".join(
    f"-from:{sender}" for sender in INBOX_DESK_AUTOMATED_SENDERS
)
# The desk's second fetch: mail the user may have to act on, which banks and billing send
# from the automated senders the Primary filter leaves out. Step 5 still classifies each one.
INBOX_DESK_ACTION_MAIL_TERMS: Final[tuple[str, ...]] = (
    "declined",
    "(insufficient funds)",
    "(payment failed)",
    "(payment unsuccessful)",
    "(security alert)",
    "(unusual activity)",
    "expiring",
    "expires",
    "suspended",
    "overdue",
    "(past due)",
    "(action required)",
)
# Routine sign-in notices and codes ask nothing of the user, so the action fetch leaves them out.
INBOX_DESK_ROUTINE_SIGN_IN_TERMS: Final[tuple[str, ...]] = (
    "(new sign-in)",
    "(new login)",
    "(new device)",
    "(verification code)",
    "(security code)",
    "(login code)",
    "(sign-in code)",
)
# A security problem is fetched whatever else its subject says, sign-in words included.
INBOX_DESK_SECURITY_PROBLEM_TERMS: Final[tuple[str, ...]] = (
    "blocked",
    "locked",
    "suspicious",
    "unrecognised",
    "unrecognized",
    "compromised",
    "(password changed)",
    "(password was changed)",
    "(recovery changed)",
    "(recovery email)",
    "(recovery phone)",
    "(two-factor enabled)",
    "(two-factor removed)",
    "(2-step verification)",
    "(security settings)",
    "(password updated)",
    "(turned off)",
    "disabled",
)
# Gmail's (a b) is every word, so no quote reaches the prompt's quoted query, and no brace
# reaches the run prompt's str.format.
INBOX_DESK_ACTION_MAIL_FILTER: Final[str] = (
    "in:inbox ((("
    + " OR ".join(f"subject:{term}" for term in INBOX_DESK_ACTION_MAIL_TERMS)
    + ") "
    + " ".join(f"-subject:{term}" for term in INBOX_DESK_ROUTINE_SIGN_IN_TERMS)
    + ") OR ("
    + " OR ".join(f"subject:{term}" for term in INBOX_DESK_SECURITY_PROBLEM_TERMS)
    + "))"
)
# The desk's findings are read in seconds: words per finding, per thread summary its
# mail subagent returns, and FYI lines.
INBOX_DESK_BRIEFING_ITEM_MAX_WORDS: Final[int] = 12
INBOX_DESK_SUMMARY_MAX_WORDS: Final[int] = 25
INBOX_DESK_FYI_MAX_LINES: Final[int] = 5
# Days a high-confidence pattern must hold before the desk suggests a Gmail change from it.
INBOX_DESK_SUGGEST_AFTER_DAYS: Final[int] = 3
# Heads the Current State line older desks kept their asked-once questions on, before Desk state.
INBOX_DESK_ASKED_ONCE: Final[str] = "Asked once"
# The one writer of a desk's Desk state: its account cursors and the questions it asked once.
RECORD_INBOX_DESK_PROGRESS_TOOL: Final[str] = "record_inbox_desk_progress"
CHECK_ACCESS_TOOL: Final[str] = "check_access"


class InboxDeskAsk(StrEnum):
    """What the desk does only once the user says yes, each asked at most once ever."""

    TODOS = "todos"


# First retry delay of a failed provisioning; each further try doubles it.
INBOX_DESK_PROVISION_RETRY_DELAY: Final[timedelta] = timedelta(minutes=2)

# How many times a failed tracked-todo run is retried, and how long each retry waits.
MAX_RETRY_ATTEMPTS: Final[int] = 3
RETRY_BACKOFF: Final[list[timedelta]] = [timedelta(hours=1), timedelta(hours=4)]
# How long one run of a todo may hold its execution lock.
LOCK_TTL_SECONDS: Final[int] = 1800
# Held by whichever run of a todo is going: a scheduled or triggered run, or an approval resume.
RUN_LOCK_KEY: Final[str] = "gaia_todo_exec:{todo_id}"

# An approval resume that lands mid-execution waits for the lock instead of vanishing.
# Bounded, because a todo stuck under the 30-minute lock TTL must eventually give
# up loudly rather than re-enqueue itself forever.
LOCK_DEFER_BACKOFF: Final[list[timedelta]] = [
    timedelta(minutes=1),
    timedelta(minutes=3),
    timedelta(minutes=10),
]
# The daily cost-budget feature a triggered todo run charges against.
TRIGGER_TODO_FEATURE_KEY: Final[str] = "trigger_todo_executions"

# Days after today that count as "upcoming" in the sidebar, the Upcoming page and the agent.
TODO_UPCOMING_DAYS: Final[int] = 7
# Previews per bucket in the agent's todos summary.
TODO_SUMMARY_PREVIEW_LIMIT: Final[int] = 5
# Top-N labels in the todo stats and the agent's label list.
TODO_STATS_LABEL_LIMIT: Final[int] = 50
