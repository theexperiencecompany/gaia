"""Background executor constants.

Shared key names and internal markers used by the background executor run and
its handoff to the comms agent. Centralized so the executor runner, capture,
and any future consumers reference a single source of truth.
"""

from app.constants.agents import AgentTag, wrap_agent_payload

# User-facing text when a run crashed outright. Said plainly, because part of the
# work may already have happened: a re-run is the caller's call, never GAIA's.
EXECUTOR_CRASH_MESSAGE = (
    "The background task stopped before it finished, so there is no result and part "
    "of the work may have already happened. Lead with that: tell the user plainly it "
    "could not be completed. Anything that depended on it did not happen either, so "
    "do not answer their question as if it had (no time, place or confirmation for "
    "something that was never set up). Then ask how they would like to proceed. "
    "Never offer to re-run it yourself, and never claim a result."
)
# Follows EXECUTOR_CRASH_MESSAGE when the run had begun: what it did, for the user to hear how far it got.
EXECUTOR_CRASH_PROGRESS = (
    "\nSay in a few plain words how far it got, from the steps it took below. They say what it "
    "set out to do, not that it worked, and the last one may not have finished:\n{steps}"
)

# agent:run_failed reasons for executor failures that are not a raised exception.
EXECUTOR_ERROR_PREP_FAILED = "executor_prep_failed"
#: The run ended with no answer at all; it is delivered as EXECUTOR_CRASH_MESSAGE.
EXECUTOR_ERROR_NO_ANSWER = "no_answer"

# The worker job that continues an executor run paused at the end of its time slot.
CONTINUE_EXECUTOR_RUN_TASK = "continue_executor_run"

# Opens a run started for inbox work no live run will absorb; the entries arrive through the
# drain hook. Tagged, so it is never read as a request: what it carries continues the
# request that waited for it.
EXECUTOR_CARRY_TASK = wrap_agent_payload(
    AgentTag.CARRIED_WORK,
    "New work arrived in this conversation after your previous turn ended. Read it and act on it.",
)


# Stamped onto an injected inbox message so a later drain pass recognises it as
# already committed to the thread — the drain's whole basis of idempotency: the
# thread is the record of what was delivered, so no cursor is kept in sync.
INBOX_ENTRY_ID = "inbox_entry_id"

# What a stopped run tells the run that follows it. Carries no instruction of its
# own, which is why it never counts as work (see ``ExecutorInbox.announce_interruption``).
INTERRUPTION_NOTICE = (
    "The task you were working on was INTERRUPTED by the user. Do not "
    "resume it, retry it, or finish what it left half-done unless the "
    "user asks for it again."
)

# How many of a running executor's latest tool calls comms' status note shows,
# kept in the holder's progress record (see executor_progress).
EXECUTOR_PROGRESS_MAX_CALLS = 20
