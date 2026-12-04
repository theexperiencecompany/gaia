"""What a browser result writes to the executor's thread besides itself.

Every native browser tool that reads the page answers with what it did and then
the page between SNAPSHOT_MARKER tags. A page read earlier is stale, so when a
new one arrives each older result is rewritten in the thread, under its own
message id, to its own lines with the page swapped for SNAPSHOT_COLLAPSED_STUB:
the checkpoint keeps the stub, so a later run, a summarization fold and the next
request all read it, and nothing re-trims per request.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AnyMessage, ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict

from app.agents.middleware.compaction import as_tool_message_command
from app.constants.browser_native import (
    SNAPSHOT_COLLAPSED_STUB,
    SNAPSHOT_END_MARKER,
    SNAPSHOT_MARKER,
    SNAPSHOT_TOOLS,
)


class _ThreadView(BaseModel):
    """The graph-state channel a browser result reads: the thread."""

    model_config = ConfigDict(extra="ignore")

    messages: list[AnyMessage] = []


ToolCallHandler = Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[str]]]


def has_snapshot(message: AnyMessage) -> bool:
    """Whether message is a browser result that still carries its page."""
    return (
        isinstance(message, ToolMessage)
        and message.name in SNAPSHOT_TOOLS
        and isinstance(message.content, str)
        and SNAPSHOT_MARKER in message.content
    )


def _collapsed(message: ToolMessage) -> ToolMessage:
    content = str(message.content)
    head, _, rest = content.partition(SNAPSHOT_MARKER)
    _, _, tail = rest.partition(SNAPSHOT_END_MARKER)
    return message.model_copy(update={"content": f"{head}{SNAPSHOT_COLLAPSED_STUB}{tail}"})


def retired_snapshots(thread: Sequence[AnyMessage]) -> list[ToolMessage]:
    """Return every result in thread that still carries a page, collapsed to its stub under its own id."""
    return [
        _collapsed(message)
        for message in thread
        if isinstance(message, ToolMessage) and has_snapshot(message)
    ]


class BrowserSnapshotMiddleware(AgentMiddleware):
    """Retire the executor's older page snapshots in its thread when a new page arrives."""

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: ToolCallHandler
    ) -> ToolMessage | Command[str]:
        result = await handler(request)
        # A result an inner middleware wrapped (one binding tools) still carries its one message.
        carried = as_tool_message_command(result)
        message = carried[1] if carried is not None else result
        if not isinstance(message, ToolMessage) or not has_snapshot(message):
            return result
        if request.state is None:
            raise ValueError("A browser tool ran with no graph state to retire older pages from.")
        thread = _ThreadView.model_validate(request.state).messages
        messages = [*retired_snapshots(thread), message]
        if carried is None or not isinstance(carried[0].update, dict):
            return Command(update={"messages": messages})
        command = carried[0]
        return replace(command, update={**command.update, "messages": messages})
