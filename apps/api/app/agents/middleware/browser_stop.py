"""Answer in place of the executor's model once its run must stop driving the browser.

The rules live in services/browser/native/run_stop.py: the user's site could not
be reached, or the run used its time cap. Checked before every executor model
call of a thread that drove a browser, so no model turn follows a stop: the run
ends with the stop's one message, which is its answer.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from langchain.agents.middleware.types import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, ToolMessage

from app.constants.browser_native import NativeBrowserTool
from app.constants.llm import STOP_ANSWER_METADATA_KEY
from app.models.agent_config import read_agent_configurable
from app.models.agent_models import current_run_config
from app.services.browser.native.run_stop import stop_run

_BROWSER_TOOLS = frozenset(tool.value for tool in NativeBrowserTool)


class BrowserStopMiddleware(AgentMiddleware):
    """End the executor's run with the browser's stop message instead of calling its model."""

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        run = read_agent_configurable(current_run_config())
        conversation_id, stream_id = run.conversation_id, run.stream_id
        drove = any(
            isinstance(message, ToolMessage) and message.name in _BROWSER_TOOLS
            for message in request.messages
        )
        if conversation_id and stream_id and drove:
            said = await stop_run(conversation_id, stream_id)
            if said is not None:
                stop = AIMessage(content=said, response_metadata={STOP_ANSWER_METADATA_KEY: True})
                return ModelResponse(result=[stop])
        return await handler(request)
