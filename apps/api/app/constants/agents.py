"""Internal agent-to-agent channel tags.

Tiers hand work to each other asynchronously as plain text landing in the next
tier's context; these XML-style tags frame that text as addressed to the
agent, never the user.

XML tags replace bare [MARKER] prefixes: a prefix only marks a start, so the
model must infer where the payload ends, while an open/close pair states it —
and a tag reads as machine framing rather than text worth copying, which is
exactly how [EXECUTOR_RESULT] kept surfacing in user-facing replies.

This module owns the vocabulary AND the framing, so the site that writes a tag
and the site that strips one (app/services/conversation/reply_text.py) can never
disagree.
"""

from collections.abc import Mapping
from enum import StrEnum
import re
from types import MappingProxyType
from typing import Final

from app.constants.browser import BROWSER_SESSION_TOOLS
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.general import ASK_USER_TOOL_NAME, FINISH_TASK_NAME


class AgentTag(StrEnum):
    """Tag names framing an internal payload passed between agent tiers."""

    PLATFORM_DELIVERY = "platform_delivery"
    DELIVERY_INSTRUCTIONS = "delivery_instructions"
    SUBAGENT_RESULT = "subagent_result"
    LAST_RUN = "last_run"
    PLAYBOOK_FALLBACK = "playbook_fallback"
    #: The user speaking to an executor run that is already in flight.
    USER_INTERJECTION = "user_interjection"
    #: A run the user force-stopped, told to the run that follows it.
    EXECUTOR_INTERRUPTED = "executor_interrupted"
    #: A ledger approval decision, told to the run that owns the conversation.
    HIL_DECISION = "hil_decision"
    #: What opens a run started to read work already in its inbox; the entries say what the work is.
    CARRIED_WORK = "carried_work"
    #: The executor steering a subagent run that is already in flight.
    SUBAGENT_INTERJECTION = "subagent_interjection"
    #: A subagent the executor force-stopped, told in its returned result.
    SUBAGENT_CANCELLED = "subagent_cancelled"
    #: A worker run that stopped making progress, told in its returned result.
    RUN_STALLED = "run_stalled"
    #: Why the executor may not end yet, told to it when it tries to.
    FINISH_GATE = "finish_gate"
    #: A turn-budget check-in: the run is asked about progress, not given new work.
    RUN_CHECKIN = "run_checkin"


#: Entries that would have started a run of their own had none been live: the user speaking or deciding.
TURN_TAGS: frozenset[AgentTag] = frozenset({AgentTag.USER_INTERJECTION, AgentTag.HIL_DECISION})

#: Entries that only inform: they wait for the next run's drain and never start one.
NON_WAKING_TAGS: frozenset[AgentTag] = frozenset({AgentTag.EXECUTOR_INTERRUPTED})


def wrap_agent_payload(tag: AgentTag, body: str, agent: str | None = None) -> str:
    """Frame an internal payload in its channel tag.

    agent (only carried by <subagent_result>) lets the executor tell whose
    report is whose when several land in one collection.
    """
    attribution = f' agent="{agent}"' if agent else ""
    return f"<{tag}{attribution}>\n{body.strip()}\n</{tag}>\n"


#: Tags that frame someone actually asking for something. Every other internal
#: tag frames a result, instruction or status the graph wrote, so it must never
#: be mistaken for the request the turn is working on.
REQUEST_AGENT_TAGS: frozenset[AgentTag] = frozenset(
    {AgentTag.USER_INTERJECTION, AgentTag.SUBAGENT_INTERJECTION}
)

#: Tags that open a later run of the same request: what its earlier run declared does not describe this one.
CONTINUING_AGENT_TAGS: frozenset[AgentTag] = frozenset(
    {AgentTag.HIL_DECISION, AgentTag.CARRIED_WORK}
)

#: Every internal tag name as one regex alternation, for the patterns that find them.
AGENT_TAG_NAMES_PATTERN = "|".join(tag.value for tag in AgentTag)

_LEADING_AGENT_TAG_PATTERN = re.compile(rf"<(?:{AGENT_TAG_NAMES_PATTERN})(?=[\s>])", re.IGNORECASE)


def leading_agent_tag(text: str) -> AgentTag | None:
    """Return the internal tag a payload opens with, or None for ordinary text."""
    match = _LEADING_AGENT_TAG_PATTERN.match(text.lstrip())
    return AgentTag(match.group(0)[1:].lower()) if match else None


# A replay's stream id, which is also the task id its logged work carries, so a Stop can name it.
PLAYBOOK_REPLAY_STREAM_ID_PREFIX = "playbook_"
#: Calls a playbook never replays: delegation, whose children are in the run
#: record themselves, a run's own plan and its end, and finding tools, which do no work.
PLAYBOOK_UNPICKABLE_TOOLS = frozenset(
    {
        "call_executor",
        "cancel_executor",
        "spawn_subagent",
        "retrieve_tools",
        "get_tool_schema",
        "read_manual",
        "plan_steps",
        "update_steps",
        ACTIVATE_INTEGRATION_TOOL_NAME,
        ASK_USER_TOOL_NAME,
        FINISH_TASK_NAME,
    }
)

#: What the executor steers its running background subagents with.
SUBAGENT_STEERING_TOOL_NAMES: Final = (
    "list_running_subagents",
    "message_subagent",
    "cancel_subagent",
)

#: Executor tools a spawn never gets: subagent steering, global instructions (a spawn
#: mines untrusted output) and the executor's own browser.
#: activate_integration stays: a spawn loads the integration its own slice needs.
EXECUTOR_SPAWN_EXCLUDED_TOOLS = frozenset(
    {
        *SUBAGENT_STEERING_TOOL_NAMES,
        "update_user_instructions",
        *BROWSER_SESSION_TOOLS,
        # Only the executor's run can wait on the user; a spawn reports back to it.
        ASK_USER_TOOL_NAME,
    }
)

#: A tool result at least this long (about 7k tokens) is re-read on every later
#: model call of the turn, so the agent that can spawn is pointed at spawns for
#: any further reading of that size.
LARGE_TOOL_RESULT_CHARS = 25_000

#: How many of a task's newest runs its playbook is written from.
PLAYBOOK_LEARN_FROM_RUNS = 3
#: After how many good runs of the same words one is written when there is none.
PLAYBOOK_LEARN_AT = frozenset({3, 6, 12, 24})
#: After this many playbooks in a row broke, the task stays with the agent.
PLAYBOOK_BREAKS_LIMIT = 3
PLAYBOOK_LEARN_ATTEMPTS = 3
PLAYBOOK_LEARN_LABEL = "playbook_learn"

#: What separates a tool's result from a note a middleware appends to it in
#: band for the model (the loop guard's repeat warning). The record reads the
#: result as the JSON document before this separator; the note is not data.
TOOL_RESULT_NOTE_SEPARATOR = "\n\n"

#: The Unix second a read tool's query ran. Stamped on every result, found or
#: not, so it is bookkeeping like the envelope's successful flag, never data.
TOOL_RESULT_FETCHED_AT_KEY = "fetched_at"

#: How many of a task's recent runs an empty result is judged against: enough to
#: still hold last weekend's quiet days on a task that runs daily.
PLAYBOOK_SUSPECT_BASELINE_WINDOW = 7

#: Closes every executor brief's definition of done. A memory of the same task
#: once stood in for the run: "log me in" came back "already done" with no browser.
DONE_EVIDENCE_RULE = (
    "An item that asks for an action, or for what a page or account shows now, is met "
    "only by a tool call in this run. A memory, or an earlier run of the same task, never meets it."
)


#: Closes a brief's definition of done: read right before acting, it is what makes the model use then=finish.
LAST_ACTION_RULE = "On the call that completes this, set then=finish and write ends_run_with."


class TimeHorizon(StrEnum):
    """How long a delegated request needs attention; comms sets it on call_executor."""

    ONE_SHOT = "one_shot"
    DEADLINE = "deadline"
    ONGOING = "ongoing"


class OutcomeState(StrEnum):
    """How an executor run left the user's request, declared on finish_task."""

    DONE = "done"
    SCHEDULE = "schedule"
    SUBSCRIBE = "subscribe"


#: When each outcome is the true one: what finish_task tells the model, and its refusal repeats.
OUTCOME_MEANS: Mapping[OutcomeState, str] = MappingProxyType(
    {
        OutcomeState.DONE: "met by tool calls in this run",
        OutcomeState.SCHEDULE: (
            "GAIA is woken later, by a task set in this run, the task whose brief says so, the "
            "record's check_again or a browser task started here (a reminder only pings the user "
            "and does not count)"
        ),
        OutcomeState.SUBSCRIBE: "a trigger watch set in this run wakes it",
    }
)
OUTCOMES_EXPLAINED = " ".join(f"{outcome}: {means}." for outcome, means in OUTCOME_MEANS.items())


#: The calls whose success backs a declared outcome (outcome_review.review_outcome), each with the
#: arguments that leave something to wake GAIA again; the user's own to-do or reminder wakes nobody.
OUTCOME_WAKING_ARGS: Final[Mapping[str, tuple[str, ...]]] = {
    "create_tasks": ("starts", "check_again", "email_thread"),
    "update_tasks": ("check_again",),
    "start_task_when": ("start",),
}
#: Of those, the ones that listen for something rather than look again at a time.
OUTCOME_LISTENING_ARGS: Final[Mapping[str, tuple[str, ...]]] = {
    "create_tasks": ("starts", "email_thread"),
    "start_task_when": ("start",),
}
#: The argument saying whose task it is: one for the user wakes nobody.
OUTCOME_OWNER_ARG = "who"
#: The task tools that take several at once, by the argument listing them: each item stands alone.
TASK_ITEMS_ARGS: Final[Mapping[str, str]] = {
    "create_tasks": "tasks",
    "update_tasks": "changes",
    "complete_tasks": "tasks",
}
OUTCOME_COMPLETE_TOOL = "complete_tasks"

#: Every run of a task is briefed with one of these, on how it may leave the task, and must end
#: with a record. outcome_review reads it off the brief, so the two cannot drift apart.
#: Nothing else will start it: the run finishes the task or says when to look next.
TASK_REARM_TAG = "<task_rearm>"
#: It starts again on its own, which backs a schedule outcome, until the run finishes it.
TASK_WAKES_AGAIN_TAG = "<task_wakes_again>"
#: It repeats, or only the user starts it: no run finishes it.
TASK_STAYS_TAG = "<task_stays>"
TASK_RUN_TAGS: Final = (TASK_REARM_TAG, TASK_WAKES_AGAIN_TAG, TASK_STAYS_TAG)


#: What the executor brief tells the run each horizon demands before it may finish.
TIME_HORIZON_BRIEF: dict[TimeHorizon, str] = {
    TimeHorizon.ONE_SHOT: "one_shot: finish it in this run.",
    TimeHorizon.DEADLINE: (
        "deadline: unless it is fully done in this run, leave a task of yours that wakes "
        "you before the date."
    ),
    TimeHorizon.ONGOING: (
        "ongoing: it needs attention after this run. Leave a task of yours that repeats, "
        "listens or has a next check before you finish."
    ),
}

#: What a delegator reads when a worker ended with no answer. Silence is not success:
#: the literal "Task completed" once stood in here and comms told the user it was done.
NO_ANSWER_NOTICE = (
    "{name} ended without reporting a result, so nothing confirms any of it happened. "
    "Treat the work as not done, and never report it as done without other evidence."
)

#: What a delegator reads when a worker run stopped making progress: blocked, with its report.
_STALLED_REPORT_FOLLOWS = "Its report on what it finished and what is left:\n"
RUN_STALLED_NOTICE = (
    "outcome: blocked\nreason: no_progress\n"
    "{name} stopped after {segments} segments without progress, repeating work it had "
    f"already done. {_STALLED_REPORT_FOLLOWS}{{report}}"
)


def stalled_report(payload: str) -> str | None:
    """Return a stalled run's own report out of its payload, or None for a run that did not stall."""
    if leading_agent_tag(payload) is not AgentTag.RUN_STALLED:
        return None
    report = payload.partition(_STALLED_REPORT_FOLLOWS)[2]
    return report.rpartition(f"</{AgentTag.RUN_STALLED}>")[0].strip()
