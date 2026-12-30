"""Start a run already holding the integrations it was handed.

Whoever starts an executor run often knows which app it needs: comms names it in the
handoff, a todo holds its watches. Left to the model, the same choice cost a search and an
activation before any work. The run's first step makes those activate_integration calls
itself, so an app that is not connected, a card, an approval and the run record all behave
as they do when the model asks.
"""

from collections.abc import Sequence
from typing import TypedDict, cast, override
from uuid import uuid4

from langchain.agents.middleware.types import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AnyMessage, ToolCall

from app.agents.core.delegation_window import running_turn_start
from app.agents.core.subagents.integration_activation import still_active
from app.agents.middleware.executor import ModelCallHandler
from app.agents.middleware.runtime_adapter import GaiaAgentState
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.executor import INBOX_ENTRY_ID
from app.constants.llm import OPENING_STEP_METADATA_KEY
from shared.py.wide_events import log


class _ActivateArgs(TypedDict, total=False):
    integration_id: object


def _attempted_activations(running: Sequence[AnyMessage]) -> set[str]:
    """Return integration ids already requested by an activation call in this run."""
    attempted: set[str] = set()
    for message in running:
        if not isinstance(message, AIMessage):
            continue
        calls: Sequence[ToolCall] = message.tool_calls
        for call in calls:
            if call["name"] == ACTIVATE_INTEGRATION_TOOL_NAME:
                args: _ActivateArgs = cast("_ActivateArgs", call["args"])
                iid = args.get("integration_id")
                if isinstance(iid, str):
                    attempted.add(iid)
    return attempted


def _to_open(opens_with: Sequence[str], messages: Sequence[AnyMessage]) -> list[str]:
    """Return the integrations a run that has not taken a step yet still has to activate.

    Sorted, so two runs handed the same ones open on the same guides.
    """
    start = running_turn_start(messages)
    # What the user adds mid-run reads as a request, but the run it lands in is under way.
    while start is not None and INBOX_ENTRY_ID in messages[start].additional_kwargs:
        start = running_turn_start(messages[:start])
    running = messages[start or 0 :]
    if any(
        isinstance(message, AIMessage)
        and not message.response_metadata.get(OPENING_STEP_METADATA_KEY)
        for message in running
    ):
        return []
    attempted = _attempted_activations(running)
    return [
        name
        for name in sorted(set(opens_with))
        if name not in attempted and not still_active(messages, name)
    ]


class OpeningActivationsMiddleware(AgentMiddleware):
    """Answer a run's first model call with the activations it was handed, instead of the model."""

    @override
    async def awrap_model_call(
        self, request: ModelRequest, handler: ModelCallHandler
    ) -> ModelResponse:
        state: GaiaAgentState = cast("GaiaAgentState", request.state)
        opening = _to_open(state.get("opens_with", []), request.messages)
        if not opening:
            return await handler(request)
        log.set_ns("executor", opened_with=opening)
        calls: list[ToolCall] = [
            ToolCall(
                name=ACTIVATE_INTEGRATION_TOOL_NAME,
                args={"integration_id": integration_id},
                id=f"call_{uuid4().hex}",
            )
            for integration_id in opening
        ]
        step = AIMessage(
            content="", tool_calls=calls, response_metadata={OPENING_STEP_METADATA_KEY: True}
        )
        return ModelResponse(result=[step])
