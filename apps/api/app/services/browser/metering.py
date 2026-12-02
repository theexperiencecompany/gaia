"""Charge one browser model call to the user's budget the moment it lands."""

from app.services.browser.ledger import ModelCall
from app.services.llm_metering import LLMCallContext, TokenUsage, record_llm_call
from app.utils.background_tasks import spawn_background_task


def meter_call(
    call: ModelCall, *, user_id: str | None, root_request_id: str | None, agent_name: str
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
            context=LLMCallContext(agent_name=agent_name, background=False, charge_to_budget=True),
        ),
        name="browser_meter_call",
    )
