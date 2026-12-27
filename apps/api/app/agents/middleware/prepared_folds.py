"""History summaries started ahead of a worker run's fold, held until the run reaches its trigger.

In memory, not Redis: a run lives in one process, and a lost entry only costs an inline fold.
A timer and a task each keep the context they were made in, and a run's context holds the whole
run: every message and streamed chunk. So the timer gets an empty one, and the task is let go.
"""

from __future__ import annotations

import asyncio
from contextvars import Context
from dataclasses import dataclass

from langchain_core.messages import AIMessage, AnyMessage, ToolCall, ToolMessage

from app.constants.summarization import PREPARED_FOLD_TTL_SECONDS


@dataclass(frozen=True)
class PreparedFold:
    """The messages a fold will take out and the running summary of them."""

    folded: list[AnyMessage]
    summary: asyncio.Future[str | None]

    def fits(self, conversation: list[AnyMessage], verbatim: frozenset[str]) -> bool:
        """Return whether the fold can still replace its messages in conversation.

        Each must be there unchanged and free to go, and no tool result may stay without its call.
        """
        current = {m.id: m for m in conversation}
        if any(m.id in verbatim or current.get(m.id) != m for m in self.folded):
            return False
        gone = {m.id for m in self.folded}
        made: list[ToolCall] = [
            tc for m in self.folded if isinstance(m, AIMessage) for tc in m.tool_calls
        ]
        calls = {tc["id"] for tc in made}
        return not any(
            isinstance(m, ToolMessage) and m.id not in gone and m.tool_call_id in calls
            for m in conversation
        )


def outcome_of(task: asyncio.Task[str | None]) -> asyncio.Future[str | None]:
    """Return a future for the task's outcome that lets go of the task, and so its run, once it ends; cancelling it cancels the task."""
    outcome = asyncio.Future[str | None]()

    def copy(done: asyncio.Task[str | None]) -> None:
        if outcome.done():
            return
        if done.cancelled():
            outcome.cancel()
        elif (error := done.exception()) is not None:
            outcome.set_exception(error)
            # Read here, so a fold nobody takes is not reported twice: the task's spawner reports it.
            outcome.exception()
        else:
            outcome.set_result(done.result())

    def pass_cancel(asked: asyncio.Future[str | None]) -> None:
        if asked.cancelled():
            task.cancel()

    task.add_done_callback(copy)
    outcome.add_done_callback(pass_cancel)
    return outcome


class PreparedFolds:
    """One prepared fold per thread, each dropped once taken or PREPARED_FOLD_TTL_SECONDS after it was added."""

    def __init__(self) -> None:
        self._by_thread: dict[str, PreparedFold] = {}
        self._expiries: dict[str, asyncio.TimerHandle] = {}

    def get(self, thread_id: str) -> PreparedFold | None:
        """Return the thread's prepared fold, leaving it in place."""
        return self._by_thread.get(thread_id)

    def add(self, thread_id: str, fold: PreparedFold) -> None:
        """Hold fold for the thread, replacing an earlier one."""
        self.take(thread_id)
        self._by_thread[thread_id] = fold
        self._expiries[thread_id] = asyncio.get_running_loop().call_later(
            PREPARED_FOLD_TTL_SECONDS, self.take, thread_id, context=Context()
        )

    def take(self, thread_id: str) -> PreparedFold | None:
        """Remove and return the thread's prepared fold."""
        expiry = self._expiries.pop(thread_id, None)
        if expiry is not None:
            expiry.cancel()
        return self._by_thread.pop(thread_id, None)
