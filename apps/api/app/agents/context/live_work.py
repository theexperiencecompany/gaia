"""Turn-start context for comms: the work running beside the chat.

A background executor run outlives the turn that started it, and its browser
may wait on the user. Comms is told, once at the start of each turn it answers,
what runs and what waits: the facts are written into the thread with that turn, so the request stays
append-only and every later turn keeps them as history.
"""

import asyncio

from app.agents.context.section_context import SectionContext
from app.agents.core.background.executor_progress import describe_progress, read_progress
from app.agents.core.background.executor_queue import read_executor_activity
from app.agents.core.background.running_registry import RunningSubagents
from app.constants.agents import AgentTag, wrap_agent_payload
from app.constants.log_tags import LogTag
from app.models.chat_models import ConversationSource
from app.models.executor_activity_models import ExecutorActivity
from app.services.browser.chat_task import ChatTurn, PausedStep, paused_step
from shared.py.wide_events import log


def executor_status_text(activity: ExecutorActivity, task_id: str, running: bool) -> str:
    """Say whether background work is running, and what became of the last task when it is not."""
    task = f"task_id: {task_id or 'unknown'}"
    if running:
        return f"Background work is running right now ({task}). Its result has not arrived yet."
    if activity is ExecutorActivity.DEAD:
        return (
            f"No background work is running. The last task ({task}) stopped before it "
            "finished, and its result will not arrive."
        )
    return (
        "No background work is running right now. Every earlier hand-off in this chat has "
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


def describe_paused_step(paused: PausedStep) -> str:
    """Say what the browser waits on the user for."""
    return f"Paused, waiting for the user to finish a step in the live view: {paused.reason}"


async def build_browser_task_block(ctx: SectionContext) -> str:
    """Return a <browser_task> block while a browser step waits on this chat's user.

    Only a turn answering the user's own message gets one: the user answers the
    step in chat ("done", "stop"), and a background run has nobody typing.
    """
    if ctx.execution_mode == "background" or not ctx.conversation_id or not ctx.user_id:
        return ""
    turn = ChatTurn(
        conversation_id=ctx.conversation_id,
        user_id=ctx.user_id,
        source=ConversationSource.coerce(ctx.source),
    )
    try:
        paused = await paused_step(turn)
    except Exception:
        log.error(f"{LogTag.BROWSER} Browser task status unavailable")
        return ""
    if paused is None:
        return ""
    return wrap_agent_payload(AgentTag.BROWSER_TASK, describe_paused_step(paused))
