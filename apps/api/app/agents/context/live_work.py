"""Turn-start context for comms: the work running beside the chat.

A background executor run outlives the turn that started it. Comms is told, once
at the start of each turn it answers, what runs: the facts are written into the thread with that turn, so the request stays
append-only and every later turn keeps them as history.
"""

import asyncio

from app.agents.context.section_context import SectionContext
from app.agents.core.background.executor_progress import describe_progress, read_progress
from app.agents.core.background.executor_queue import read_executor_activity
from app.agents.core.background.running_registry import RunningSubagents
from app.constants.log_tags import LogTag
from app.models.executor_activity_models import ExecutorActivity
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
