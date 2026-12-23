"""How a thread's state shows on its task."""

from collections.abc import Sequence

from app.constants.tasks import TaskFlag
from app.models.mail_thread_models import ThreadState

FLAGS = {
    ThreadState.NEEDS_REPLY: TaskFlag.NEEDS_REPLY,
    ThreadState.WAITING_FOR_REPLY: TaskFlag.WAITING_FOR_REPLY,
    ThreadState.ACTION_NEEDED: TaskFlag.ACTION_NEEDED,
}


def state_of_flags(flags: Sequence[TaskFlag]) -> ThreadState | None:
    """Return the state a task's flags show; None when they show none."""
    return next((state for state, flag in FLAGS.items() if flag in flags), None)
