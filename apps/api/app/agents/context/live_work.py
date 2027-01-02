"""Turn-start context for comms: the work running beside the chat, and outside it.

A background executor run outlives the turn that started it, and a workflow run or another
chat's work never shows in this one. Comms is told, once at the start of each turn it answers,
what runs: the facts are written into the thread with that turn, so the request stays
append-only and every later turn keeps them as history.
"""

import asyncio
from collections.abc import Sequence

from app.agents.context.section_context import SectionContext
from app.agents.context.tiers import AgentTier
from app.agents.core.background.executor_progress import describe_progress, read_progress
from app.agents.core.background.executor_queue import read_executor_activity
from app.agents.core.background.running_registry import RunningSubagents
from app.constants.chat import ConversationSource
from app.constants.log_tags import LogTag
from app.models.executor_activity_models import ExecutorActivity
from app.services.browser.chat_browsers import describe_chat_browsers
from app.services.conversation.running_work import RunningWork, running_elsewhere
from app.services.hil.when import UserClock, say_moment
from app.utils.timezone import Timezone
from shared.py.wide_events import log


def executor_status_text(activity: ExecutorActivity, task_id: str, running: bool) -> str:
    """Say whether background work is running, and what became of the last task when it is not."""
    task = f"task_id: {task_id or 'unknown'}"
    if running:
        return f"Background work is running right now ({task}). Its result has not arrived yet."
    if activity is ExecutorActivity.DEAD:
        return (
            f"No background work is running in this chat. The last task ({task}) stopped before it "
            "finished, and its result will not arrive."
        )
    return (
        "No background work is running in this chat right now. Every earlier hand-off in this chat has "
        "finished or stopped, even one whose result you have not seen."
    )


async def build_executor_status_block(ctx: SectionContext) -> str:
    """Return the conversation's background-work status, read from the busy lock and the subagent registry."""
    if not ctx.conversation_id:
        return ""
    try:
        snapshot, subagents = await asyncio.gather(
            read_executor_activity(ctx.conversation_id),
            RunningSubagents(ctx.conversation_id).live(),
        )
        running = snapshot.activity is ExecutorActivity.RUNNING or bool(subagents)
        text = executor_status_text(snapshot.activity, snapshot.task_id, running)
        if snapshot.activity is ExecutorActivity.RUNNING:
            progress = describe_progress(await read_progress(ctx.conversation_id, snapshot.holder))
            if progress:
                text = f"{text} What it has done so far:\n{progress}"
        return text
    except Exception:
        log.error(f"{LogTag.AGENT} Executor status unavailable")
        return ""


#: Beside the list, where the choice is made: told only in the general instructions, the model
#: answered "stop that workflow" by stopping every one listed.
WHICH_ONE_TO_STOP = (
    'More than one is running, so words that fit several of them ("stop that workflow") do not say '
    "which: stop nothing and ask which one, by name and start time. Stop several only when they ask "
    "for all of them, or name each."
)


def running_elsewhere_text(running: Sequence[RunningWork], clock: UserClock) -> str:
    """List what runs outside this chat, each with the id that stops it, its name and its start; empty for nothing.

    With several, how to tell which one a request to stop means.
    """
    if not running:
        return ""
    lines = [
        f"- id={work.id} | {work.name} | started {say_moment(work.started_at, clock)}"
        f"{' | waiting for their approval' if work.awaits_approval else ''}"
        for work in running
    ]
    if len(running) > 1:
        lines.append(WHICH_ONE_TO_STOP)
    return "Running for them outside this chat right now:\n" + "\n".join(lines)


#: Beside the list: the model passed "is any form still waiting?" to the running work, which answers only at its end.
ASKED_ABOUT_BROWSERS = (
    "Asked how it is going or what is ready: this list is the answer. Say it yourself now, queued "
    "ones by name, without call_executor."
)


async def build_chat_browsers_block(ctx: SectionContext) -> str:
    """List the chat's open browsers, so a turn can say what is ready and act on the one the user means."""
    if not ctx.conversation_id:
        return ""
    try:
        browsers = await describe_chat_browsers(ctx.conversation_id)
    except Exception as e:
        log.error(f"{LogTag.AGENT} Chat browsers unavailable", error_type=type(e).__name__)
        return ""
    if not browsers or ctx.tier is not AgentTier.COMMS:
        return browsers
    return f"{browsers}\n{ASKED_ABOUT_BROWSERS}"


async def build_running_elsewhere_block(ctx: SectionContext) -> str:
    """List the user's work running outside this chat, for the turns a person can ask to stop it in.

    A background run has nobody to ask, and an outside app must not learn what else the user has going.
    """
    if not ctx.user_id or not ctx.conversation_id or ctx.execution_mode == "background":
        return ""
    if ConversationSource.coerce(ctx.source) is ConversationSource.MCP:
        return ""
    try:
        running = await running_elsewhere(ctx.user_id, ctx.conversation_id)
    except Exception:
        log.error(f"{LogTag.AGENT} Work running elsewhere unavailable")
        return ""
    return running_elsewhere_text(running, UserClock.current(Timezone.parse(ctx.user_timezone)))
