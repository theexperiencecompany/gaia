"""Bind the executor run's one browser toolset: its own tools (BROWSER_NATIVE) or browser_task.

The executor graph is one per process and binds both; the run's browser_mode,
decided from the user's flag when the run starts, picks which one the model sees.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.tools import BaseTool

from app.constants.browser import BROWSER_TASK_TOOL, BrowserMode
from app.constants.browser_native import NativeBrowserTool
from app.models.agent_models import agent_configurable, current_run_config

ModelCallHandler = Callable[[ModelRequest], Awaitable[ModelResponse]]

_HIDDEN: dict[BrowserMode, frozenset[str]] = {
    BrowserMode.NATIVE: frozenset({BROWSER_TASK_TOOL}),
    BrowserMode.JOB: frozenset(NativeBrowserTool),
}


class BrowserToolsetMiddleware(AgentMiddleware):
    """Leave the model only the run's own browser tools."""

    async def awrap_model_call(
        self, request: ModelRequest, handler: ModelCallHandler
    ) -> ModelResponse:
        mode = agent_configurable(current_run_config()).get("browser_mode", BrowserMode.JOB)
        hidden = _HIDDEN[mode]
        tools = [t for t in request.tools if not (isinstance(t, BaseTool) and t.name in hidden)]
        return await handler(request.override(tools=tools))
