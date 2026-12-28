"""The conversation steps running in the test's process, read off the app's own background tasks."""

import asyncio

from app.utils import background_tasks

_STEP_TASK_NAMES = frozenset({"conversation_step", "conversation_history_fold"})


def running_steps() -> tuple[asyncio.Task[object], ...]:
    """Return the running steps and history folds."""
    return tuple(t for t in background_tasks._background_tasks if t.get_name() in _STEP_TASK_NAMES)
