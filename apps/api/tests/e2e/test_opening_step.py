"""The step a run opens with loads what it was handed: no model wrote it, so nothing books it as a call."""

from unittest.mock import AsyncMock, patch

import pytest

from app.agents.context.tiers import AgentTier
from app.agents.middleware import accounting
from tests.e2e._harness.agent_requests import DONE, agent_requests, load

pytestmark = pytest.mark.e2e


@pytest.mark.regression
async def test_only_the_calls_a_model_answered_are_metered() -> None:
    """Regression: every run that opened with an app logged an error and wrote a no_usage ledger row."""
    metered = AsyncMock(return_value=0.0)

    with patch.object(accounting, "record_llm_call", metered):
        bodies = await agent_requests(
            AgentTier.EXECUTOR, [load("get_weather"), DONE], opens_with=["reminders"]
        )

    assert metered.await_count == len(bodies)
    assert all(call.kwargs["usage"]["input_tokens"] for call in metered.await_args_list)
