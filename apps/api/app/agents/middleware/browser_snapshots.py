"""Keep only the newest page snapshot in the executor's model request; older ones become a one-line stub.

Every native browser tool answers with what it did and then the page between
SNAPSHOT_MARKER tags. A page read three steps ago is stale and costs its full
size on every later call, so each request keeps an older result's own lines and
swaps its page for SNAPSHOT_COLLAPSED_STUB. Only the request is trimmed, never
the thread: the newest snapshot is always whole, and a replay reads the same.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AnyMessage, ToolMessage

from app.constants.browser_native import (
    SNAPSHOT_COLLAPSED_STUB,
    SNAPSHOT_END_MARKER,
    SNAPSHOT_MARKER,
    SNAPSHOT_TOOLS,
)

ModelCallHandler = Callable[[ModelRequest], Awaitable[ModelResponse]]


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


def trim_snapshots(messages: list[AnyMessage]) -> list[AnyMessage]:
    """Return messages with every page snapshot but the newest collapsed to a stub."""
    newest = next((i for i in range(len(messages) - 1, -1, -1) if _has_snapshot(messages[i])), None)
    return [
        _collapsed(message)
        if i != newest and isinstance(message, ToolMessage) and _has_snapshot(message)
        else message
        for i, message in enumerate(messages)
    ]


class BrowserSnapshotTrimMiddleware(AgentMiddleware):
    """Send the executor's model only the newest page snapshot."""

    async def awrap_model_call(
        self, request: ModelRequest, handler: ModelCallHandler
    ) -> ModelResponse:
        return await handler(request.override(messages=trim_snapshots(request.messages)))
