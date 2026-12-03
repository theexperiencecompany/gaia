"""What a browser result writes to the executor's thread besides itself.

Every native browser tool that reads the page answers with what it did and then
the page between SNAPSHOT_MARKER tags. A page read earlier is stale, so when a
new one arrives each older result is rewritten in the thread, under its own
message id, to its own lines with the page swapped for SNAPSHOT_COLLAPSED_STUB:
the checkpoint keeps the stub, so a later run, a summarization fold and the next
request all read it, and nothing re-trims per request.

The first page a browser_open returns also binds the tools that drive an open
browser, which the executor does not carry until then.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import TypedDict

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AnyMessage, ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict

from app.constants.browser_native import (
    BROWSER_SESSION_TOOLS,
    SNAPSHOT_COLLAPSED_STUB,
    SNAPSHOT_END_MARKER,
    SNAPSHOT_MARKER,
    SNAPSHOT_TOOLS,
    NativeBrowserTool,
)


class _ThreadView(BaseModel):
    """The graph-state channels a browser result reads: the thread and the tools bound so far."""

    model_config = ConfigDict(extra="ignore")

    messages: list[AnyMessage] = []
    selected_tool_ids: list[str] = []


class _ThreadWrite(TypedDict, total=False):
    """What a browser result writes back: the rewritten results, and the tools it binds."""

    messages: list[AnyMessage]
    selected_tool_ids: list[str]


ToolCallHandler = Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[str]]]


def _has_snapshot(message: AnyMessage) -> bool:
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
        if isinstance(message, ToolMessage) and _has_snapshot(message)
    ]


class BrowserSnapshotMiddleware(AgentMiddleware):
    """Retire the executor's older page snapshots in its thread, and bind the session tools on the first page."""

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: ToolCallHandler
    ) -> ToolMessage | Command[str]:
        result = await handler(request)
        if not isinstance(result, ToolMessage) or not _has_snapshot(result):
            return result
        if request.state is None:
            raise ValueError("A browser tool ran with no graph state to retire older pages from.")
        state = _ThreadView.model_validate(request.state)
        update = _ThreadWrite(messages=[*retired_snapshots(state.messages), result])
        if result.name == NativeBrowserTool.OPEN:
            bound = set(state.selected_tool_ids)
            if missing := [tool.value for tool in BROWSER_SESSION_TOOLS if tool not in bound]:
                update["selected_tool_ids"] = missing
        return Command(update=update)
