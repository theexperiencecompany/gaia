"""Charge one browser model call to the user's budget the moment it lands."""

from collections.abc import Callable
from dataclasses import dataclass

from app.services.llm_metering import LLMCallContext, TokenUsage, record_llm_call
from app.utils.background_tasks import spawn_background_task


@dataclass(frozen=True)
class ModelCall:
    """One model call a browser made, as its spend is metered."""

    model: str
    #: The whole prompt, cached tokens included.
    input_tokens: int
    output_tokens: int
    #: What the provider reported the call cost; None when it reports nothing.
    cost_usd: float | None = None
    #: The part of the prompt the provider served from its cache, billed at its cached rate.
    cached_tokens: int = 0


#: Told of each model call as it lands, so spend is metered while the browser is still working.
MeterFn = Callable[[ModelCall], None]


def meter_call(
    call: ModelCall,
    *,
    user_id: str | None,
    conversation_id: str,
    root_request_id: str | None,
    agent_name: str,
) -> None:
    """Record call's spend in the background, so the budget binds while the run is still going."""
    spawn_background_task(
        record_llm_call(
            user_id=user_id,
            model_name=call.model,
            usage=TokenUsage(
                input_tokens=call.input_tokens,
                output_tokens=call.output_tokens,
                cached_tokens=call.cached_tokens,
                reasoning_tokens=0,
            ),
            root_request_id=root_request_id,
            provider_cost=call.cost_usd,
            context=LLMCallContext(
                agent_name=agent_name,
                background=False,
                charge_to_budget=True,
                conversation_id=conversation_id,
            ),
        ),
        name="browser_meter_call",
    )
