"""The step a run opens with loads what it was handed: no model wrote it, so nothing books it as a call."""

import pytest

from app.agents.context.tiers import AgentTier
from app.config.oauth_config import OAUTH_INTEGRATIONS
from tests.e2e._harness.agent_requests import DONE, agent_requests, load
from tests.model_wire import LedgerRecorder

pytestmark = pytest.mark.e2e

GAIAS_OWN_AREAS = [
    integration.id
    for integration in OAUTH_INTEGRATIONS
    if integration.managed_by == "internal" and integration.subagent_config
]


async def test_only_the_calls_a_model_answered_are_metered(llm_ledger: LedgerRecorder) -> None:
    """The opening step has no usage: metering it logged an error and wrote a no_usage ledger row."""
    bodies = await agent_requests(
        AgentTier.EXECUTOR, [load("get_weather"), DONE], opens_with=["reminders"]
    )

    rows = await llm_ledger.rows()
    assert len(rows) == len(bodies)
    assert all(row.input_tokens for row in rows)


@pytest.mark.regression
@pytest.mark.parametrize("area", GAIAS_OWN_AREAS)
async def test_one_of_gaias_own_areas_opens_with_tools_to_call(area: str) -> None:
    """Regression: opening skills bound nothing and told the model it had 0 tools."""
    (first, *_) = await agent_requests(AgentTier.EXECUTOR, [DONE], opens_with=[area])

    offered = [item["tools"] for item in first["input"] if item.get("type") == "additional_tools"]
    assert offered
