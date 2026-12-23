"""Working through what is due, one at a time, so one that breaks holds up none of the rest."""

from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import TypeVar

from shared.py.wide_events import log

_Due = TypeVar("_Due")


async def one_by_one(
    due: Sequence[_Due], do: Callable[[_Due, datetime], Awaitable[bool]], now: datetime
) -> int:
    """Do each in a transaction of its own; one that breaks is logged and comes up again next tick.

    Return how many were done.
    """
    done = 0
    for item in due:
        try:
            done += await do(item, now)
        except Exception as error:
            log.error(
                "tasks.due_work_failed",
                work=getattr(do, "__name__", repr(do)),
                due_id=getattr(item, "id", None),
                error=str(error),
                error_type=type(error).__name__,
                exc_info=True,
            )
    return done
