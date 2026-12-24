"""The fixed messages GAIA sends for events whose content never varies: one place, read by every surface.

Each reads like a text from a person, with no title: a chat gets this text alone, and its
links ride under it as buttons. The in-app list and a push also need a one-line header,
which is the only title any of them has. No model writes these, since they never vary.
"""

from typing import Final

# Something a task watches for happened, and the task only tells of it.
WATCH_FIRED: Final = "Something “{task}” is watching for just happened."
WATCH_FIRED_HEADER: Final = "{task}"

# GAIA saved memories about the user.
MEMORIES_ADDED: Final = "I picked up a few new things about you from {source}."
MEMORIES_AND_HOLO_CARD: Final = (
    "I picked up a few new things about you from {source}, and your holo card is ready."
)
MEMORIES_HEADER: Final = "New memories"
MEMORIES_FROM_INBOX: Final = "your inbox"
MEMORIES_FROM_PAST_CHATS: Final = "our past chats"

# GAIA set up tasks after the user connected an app.
TASKS_SET_UP: Final = "After you connected {integration}, I set up {tasks} for you."
TASKS_SET_UP_HEADER: Final = "New tasks"

# A connected account GAIA lost.
ACCOUNT_EXPIRED: Final = (
    "Your {integration} sign-in expired, so I can't use it until you reconnect."
)
ACCOUNT_REVOKED: Final = (
    "Access to your {integration} account was removed, so I can't use it until you reconnect."
)
ACCOUNT_LOST: Final = "I've lost access to your {integration} account until you reconnect."
ACCOUNT_PAUSED_TASKS: Final = " {tasks} {is_are} paused until then."
ACCOUNT_HEADER: Final = "Reconnect {integration}"

# The month's allowance.
ALLOWANCE_NEARLY_USED: Final = (
    "You've used most of this month's allowance. If it runs out, chat and tasks "
    "pause until {resets}."
)
TASKS_PAUSED: Final = "Your tasks are paused until {resets}, when your allowance resets."
ALLOWANCE_HEADER: Final = "Your allowance"

# A reply on the phone's lock screen that failed, or that is cards alone.
REPLY_FAILED: Final = "That didn't go through. Open the chat to try again."
REPLY_WITHOUT_WORDS: Final = "Open the chat to see it."

# A brief that failed every try.
BRIEF_FAILED: Final = "Something went wrong with today's brief."
BRIEF_FAILED_HEADER: Final = "Your brief"

# A task that could not be done.
RUN_FAILED: Final = "“{title}” didn't go through after {attempts} tries."
RUN_FAILED_ONCE: Final = "“{title}” didn't go through."
RUN_NEXT_OCCURRENCE: Final = " I'll try again at its next scheduled time."
RUN_STOPPED: Final = " It's stopped until you take a look."
RUN_HEADER: Final = "{title} didn't go through"

# A usage limit, wherever it binds: a refused message, or a reply stopped partway.
PRO_LIFTS_IT: Final = " Pro gives you a lot more room."
DAILY_REFUSAL: Final = "You've used today's allowance, so I can't reply until it resets."
MONTHLY_REFUSAL: Final = (
    "You've used this month's allowance, so I can't reply until it resets on {resets}."
)
QUOTA_USED_TODAY: Final = "You've hit today's limit for {feature}. It resets tomorrow."
QUOTA_USED_THIS_MONTH: Final = "You've hit this month's limit for {feature}. It resets on {resets}."
QUOTA_USED: Final = "You've hit your limit for {feature} for now."
PLAN_REQUIRED: Final = "{feature} comes with {plan}. Upgrade to use it."
REPLY_STOPPED_DAY: Final = "I stopped partway because you've used today's allowance."
REPLY_STOPPED_MONTH: Final = (
    "I stopped partway because you've used this month's allowance. It resets on {resets}."
)
REPLY_STOPPED_REQUEST: Final = (
    "That was too big to finish in one go, so I stopped partway. Try a smaller piece of it."
)

# What the user reads when GAIA's writer is down and an ask must still reach them: the run's own words.
ASK_FALLBACK_QUESTION: Final = "I need your answer on this: {question}"
ASK_FALLBACK_APPROVAL: Final = "I need your OK for this: {action}"
ASK_FALLBACK_BROWSER: Final = "I need you to take this step in the browser: {step}"
ASK_FALLBACK_HEADER: Final = "GAIA needs you"
