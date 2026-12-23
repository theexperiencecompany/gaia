"""The values and limits of the tasks GAIA works."""

from datetime import timedelta
from enum import StrEnum
import re
from typing import Final

from app.constants.chat import MAX_MESSAGE_LENGTH

#: A mail-thread task with no reply owed or awaited expires this long after the thread's last email.
THREAD_QUIET_DAYS: Final[int] = 7


class WaitingOn(StrEnum):
    """What an open, non-repeating task is waiting for until its next check."""

    TIME = "time"
    EVENT = "event"
    SUBTASKS = "sub_todos"
    UNPLANNED = "unplanned"


class TaskCompleter(StrEnum):
    """Who closed a task, so a recap credits each completion to whoever finished it."""

    #: The user marked it done: in the app, or by asking GAIA in chat.
    USER = "user"
    #: GAIA finished a task of its own.
    GAIA = "gaia"
    #: An event the task watched fired and closed it.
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
    """Why a scheduled run of a non-repeating task woke, read off its open state."""

    SCHEDULED_CHECK = "scheduled_check"
    BACKUP_CHECK = "backup_check"
    SUBTASK_CHECK = "sub_todo_check"
    PLAN_IT = "plan_it"


# How far out a next check may be set, so a task can't be silenced with a far date.
# A task may live for months; it looks again at least this often.
MAX_NEXT_CHECK_AHEAD: Final[timedelta] = timedelta(days=14)
# When a run ends with no next step even after being sent back, code sets one this far out.
OPEN_STATE_REPAIR_CHECK: Final[timedelta] = timedelta(days=1)
# Spread of a check time code picks for many tasks at once (a cost-wall reset),
# so tasks given it in the same minute don't all fire in one minute again.
CODE_SET_CHECK_SPREAD: Final[timedelta] = timedelta(hours=1)
# How soon a parent waiting on its subtasks runs after one of them completes.
SUBTASK_PARENT_WAKE_DELAY: Final[timedelta] = timedelta(seconds=30)

# How much of activity.md (from the end) a scheduled run sees in its prompt:
# enough for the recent trail, bounded so a long-lived repeating task does not
# grow the prompt without limit. Older entries stay readable via the file.
ACTIVITY_PROMPT_TAIL_CHARS: Final[int] = 4_000

# How much of canvas.md a prompt carries, head and tail kept, middle trimmed. An
# uncapped canvas pushed a task's run past MAX_MESSAGE_LENGTH and failed
# it on every retry; two fifths of that cap leaves room for the rest of the prompt.
CANVAS_PROMPT_MAX_CHARS: Final[int] = MAX_MESSAGE_LENGTH * 2 // 5
# Most of a triggered run's event data inlined in its prompt; the run can fetch the source.
TRIGGER_EVENTS_PROMPT_MAX_CHARS: Final[int] = MAX_MESSAGE_LENGTH // 5


class TaskWakeKind(StrEnum):
    """What woke a task's run: its schedule, a watched event, an approval, or a watch ending unmet."""

    SCHEDULE = "schedule"
    TRIGGER = "trigger"
    APPROVAL = "approval"
    WATCH_EXPIRED = "watch_expired"


# The sections every canvas.md carries exactly once, in this order. Activity
# (dated "### YYYY-MM-DD" entries, any run log) belongs in activity.md, never here.
CANVAS_STANDING_RULES_SECTION: Final[str] = "Standing rules"
CANVAS_KEY_DETAILS_SECTION: Final[str] = "Key Details"
# What makes the task done, and where the proof will show up: what every run checks against.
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
# Most of a task's Key Details its delivery decision reads.
DELIVERY_KEY_DETAILS_MAX_CHARS: Final[int] = 1500

# How many referenced tasks a run reads Learnings from.
REFERENCED_TASKS_PROMPT_LIMIT: Final[int] = 5

# Top-level tasks in every agent's YOUR OPEN TASKS block; subtasks fold into a count.
ACTIVE_TRACKED_SUMMARY_LIMIT: Final[int] = 15

# Open subtasks a parent's run reads, and how much of each one's Current State.
SUBTASKS_PROMPT_LIMIT: Final[int] = 50
SUBTASK_STATE_EXCERPT_CHARS: Final[int] = 300


# Where a ping meets follow-through: one rule, read by comms, the executor and the manual.
PING_WITH_FOLLOW_THROUGH_RULE: Final[str] = (
    "A ping that GAIA must also see through is ONE task GAIA does whose first run gives the "
    "ping: never a reminder beside it, and never the reminder alone."
)


# The standing task that reads each newly connected app account and keeps what it learns as memories.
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

# The one task per user that triages mail and owns its threads; its daily findings go into the morning brief.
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
# The one writer of a desk's Desk state: its account cursors and the questions it asked once.
RECORD_INBOX_DESK_PROGRESS_TOOL: Final[str] = "record_inbox_desk_progress"
CHECK_ACCESS_TOOL: Final[str] = "check_access"


class InboxDeskAsk(StrEnum):
    """What the desk does only once the user says yes, each asked at most once ever."""

    TODOS = "todos"


# First retry delay of a failed provisioning; each further try doubles it.
INBOX_DESK_PROVISION_RETRY_DELAY: Final[timedelta] = timedelta(minutes=2)

# The daily cost-budget feature a run started by something outside GAIA charges against.
EVENT_RUN_FEATURE_KEY: Final[str] = "event_task_runs"
