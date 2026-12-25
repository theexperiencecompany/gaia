"""History summaries started ahead of a worker run's fold, held until the run reaches its trigger.

In memory, not Redis: a run lives in one process, and a lost entry only costs an inline fold.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from langchain_core.messages import AIMessage, AnyMessage, ToolCall, ToolMessage

from app.constants.summarization import PREPARED_FOLD_TTL_SECONDS


@dataclass(frozen=True)
class PreparedFold:
    """The messages a fold will take out and the running summary of them."""

    folded: list[AnyMessage]
    summary: asyncio.Task[str | None]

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


class PreparedFolds:
    """One prepared fold per thread, each dropped once taken or PREPARED_FOLD_TTL_SECONDS after it was added."""

    def __init__(self) -> None:
        self._by_thread: dict[str, PreparedFold] = {}

    def get(self, thread_id: str) -> PreparedFold | None:
        """Return the thread's prepared fold, leaving it in place."""
        return self._by_thread.get(thread_id)

    def add(self, thread_id: str, fold: PreparedFold) -> None:
        """Hold fold for the thread, replacing an earlier one."""
        self._by_thread[thread_id] = fold
        asyncio.get_running_loop().call_later(
            PREPARED_FOLD_TTL_SECONDS, self._expire, thread_id, fold
        )

    def take(self, thread_id: str) -> PreparedFold | None:
        """Remove and return the thread's prepared fold."""
        return self._by_thread.pop(thread_id, None)

    def _expire(self, thread_id: str, fold: PreparedFold) -> None:
        if self._by_thread.get(thread_id) is fold:
            del self._by_thread[thread_id]
