"""The fixed messages GAIA sends for events whose content never varies: one place, read by every surface.

Each reads like a text from a person, with no title: a chat gets this text alone, and its
links ride under it as buttons. The in-app list and a push also need a one-line header,
which is the only title any of them has. No model writes these, since they never vary.
"""

from typing import Final

# A tracked todo that needs a look.
TODO_OVERDUE: Final = "Your “{todo}” todo is {days} overdue and has nothing scheduled."
TODO_EXPIRED: Final = "Your “{todo}” todo has passed its end date and has nothing left scheduled."
TODO_DORMANT: Final = "Your “{todo}” todo hasn't moved in {days}. Still want it?"
TODOS_DORMANT_INTRO: Final = "A few of your todos haven't moved in a while:"
TODOS_DORMANT_ITEM: Final = "- “{todo}”, untouched for {days}"
TODOS_DORMANT_OUTRO: Final = "Still want them?"
TODO_HEADER: Final = "A todo needs a look"

# An event a tracked todo watches happened, and its run had nothing to add.
WATCH_FIRED: Final = "Something your “{todo}” todo is watching for just happened."
WATCH_FIRED_HEADER: Final = "Update on a todo"

# GAIA saved memories about the user.
MEMORIES_ADDED: Final = "I picked up a few new things about you from {source}."
MEMORIES_AND_HOLO_CARD: Final = (
    "I picked up a few new things about you from {source}, and your holo card is ready."
)
MEMORIES_HEADER: Final = "New memories"
MEMORIES_FROM_INBOX: Final = "your inbox"
MEMORIES_FROM_PAST_CHATS: Final = "our past chats"

# GAIA set up workflows after the user connected an app.
WORKFLOWS_SET_UP_ONE: Final = (
    "After you connected {integration}, I set up the “{workflow}” workflow for you."
)
WORKFLOWS_SET_UP_MANY: Final = (
    "After you connected {integration}, I set up these workflows for you: {workflows}."
)
WORKFLOWS_SET_UP_HEADER: Final = "New workflows"

# A workflow paused because an app it needs isn't connected.
WORKFLOW_PAUSED_FOR_APPS: Final = (
    "Your “{workflow}” workflow is paused because {apps} {is_are} not connected. "
    "Reconnect and it picks up again on its own."
)
WORKFLOW_PAUSED_HEADER: Final = "A workflow is paused"

# A connected account GAIA lost.
ACCOUNT_EXPIRED: Final = (
    "Your {integration} sign-in expired, so I can't use it until you reconnect."
)
ACCOUNT_REVOKED: Final = (
    "Access to your {integration} account was removed, so I can't use it until you reconnect."
)
ACCOUNT_LOST: Final = "I've lost access to your {integration} account until you reconnect."
ACCOUNT_PAUSED_WORKFLOWS: Final = " {workflows} {is_are} paused until then."
ACCOUNT_HEADER: Final = "Reconnect {integration}"

# The month's allowance.
ALLOWANCE_NEARLY_USED: Final = (
    "You've used most of this month's allowance. If it runs out, chat, workflows and "
    "tracked todos pause until {resets}."
)
TODOS_PAUSED: Final = "Your tracked todos are paused until {resets}, when your allowance resets."
ALLOWANCE_HEADER: Final = "Your allowance"

# A reply on the phone's lock screen that failed, or that is cards alone.
REPLY_FAILED: Final = "That didn't go through. Open the chat to try again."
REPLY_WITHOUT_WORDS: Final = "Open the chat to see it."

# A brief that failed every try.
BRIEF_FAILED: Final = "Something went wrong with today's brief."
BRIEF_FAILED_HEADER: Final = "Your brief"

# A run that did not happen.
RUN_FAILED: Final = "{subject} didn't go through after {attempts} tries."
RUN_FAILED_ONCE: Final = "{subject} didn't go through."
RUN_OUT_OF_DAILY_USAGE: Final = "{subject} couldn't run because you've used today's allowance."
RUN_OUT_OF_MONTHLY_ALLOWANCE: Final = (
    "{subject} couldn't run because you've used this month's allowance."
)
RUN_OUT_OF_RUNS_TODAY: Final = "{subject} couldn't run because you've used today's workflow runs."
RUN_NOT_ON_PLAN: Final = "{subject} couldn't run because automated runs aren't on your plan."
RUN_NEXT_OCCURRENCE: Final = " I'll try again at its next scheduled time."
RUN_AFTER_RESET: Final = " It runs again after the reset{on}."
RUN_STOPPED: Final = " It's stopped until you take a look."
RUN_HEADER: Final = "{title} didn't run"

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

#: Said in a chat app once a temporary chat there was left idle and deleted.
TEMPORARY_CHAT_OVER = (
    "Your temporary chat is over after an hour without messages, and my copy of it is deleted. "
    "What you send now is an ordinary chat again."
)
