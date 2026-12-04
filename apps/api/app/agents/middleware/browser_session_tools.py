"""Bind the tools that drive an open browser once browser_open has returned its first page.

The executor carries only browser_open until then (build_graph.py), so a model
that never opened a browser never sees the tools that drive one.
"""

from __future__ import annotations

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict

from app.agents.middleware.browser_snapshots import ToolCallHandler, has_snapshot
from app.constants.browser_native import BROWSER_SESSION_TOOLS, NativeBrowserTool


class _BoundTools(BaseModel):
    """The graph-state channel the binding reads: the tools bound so far."""

    model_config = ConfigDict(extra="ignore")

    selected_tool_ids: list[str] = []


class BrowserSessionToolsMiddleware(AgentMiddleware):
    """Bind the browser's session tools on the first page browser_open returns."""

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: ToolCallHandler
    ) -> ToolMessage | Command[str]:
        result = await handler(request)
        if not isinstance(result, ToolMessage) or result.name != NativeBrowserTool.OPEN:
            return result
        if not has_snapshot(result):
            return result
        if request.state is None:
            raise ValueError("browser_open ran with no graph state to bind its session tools in.")
        bound = set(_BoundTools.model_validate(request.state).selected_tool_ids)
        missing = [tool.value for tool in BROWSER_SESSION_TOOLS if tool not in bound]
        if not missing:
            return result
        return Command(update={"messages": [result], "selected_tool_ids": missing})
