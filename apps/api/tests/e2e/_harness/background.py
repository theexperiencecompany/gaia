"""Drain the detached work a chat turn leaves running, by task name, deterministically."""

from __future__ import annotations

import asyncio

from app.agents.core.background.executor_runner import (
    DETACHED_EXECUTOR_TASK_NAME,
)
from app.agents.core.subagents.delegation import BACKGROUND_SUBAGENT_TASK_NAME
from app.services.conversation.composition import running_steps
from app.utils import background_tasks

#: call_executor spawns its live run unnamed, so the task carries the coroutine's name.
LIVE_EXECUTOR_TASK_NAME = "run_executor_background"


def tasks_named(*names: str) -> list[asyncio.Task[object]]:
    """Live background tasks carrying any of names.

    Filtering by name rather than draining the whole keep-alive set: that set
    also holds work which outlives a single turn, so awaiting all of it would
    hang here forever instead of failing a test.
    """
    wanted = set(names)
    return [t for t in background_tasks._background_tasks if t.get_name() in wanted]


async def drain_background_runs() -> None:
    """Wait out every conversation step, executor and background-subagent run still in flight.

    A background subagent's landing can wake a collection executor run, which can
    hand off again, and a run's end wakes its conversation's step — so this loops until all of
    them are empty. Callers keep their patches open
    across it: a run outliving its doubles would reach the real services.
    """
    while pending := [
        *tasks_named(
            LIVE_EXECUTOR_TASK_NAME,
            DETACHED_EXECUTOR_TASK_NAME,
            BACKGROUND_SUBAGENT_TASK_NAME,
        ),
        *running_steps(),
    ]:
        # Not gather: over finished tasks it never yields, so their done callbacks never run.
        await asyncio.wait(pending)
