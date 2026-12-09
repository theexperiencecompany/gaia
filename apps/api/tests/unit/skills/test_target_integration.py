"""A skill's target as callers name it, against the integration the skills table keys it by."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.agents.skills.target_integration import integration_target, target_integration_id
from app.constants.skills import EXECUTOR_SUBAGENT_ID

_MODULE = "app.agents.skills.target_integration"


@pytest.mark.parametrize(
    ("target", "integration_id"),
    [
        (EXECUTOR_SUBAGENT_ID, None),
        ("gmail_agent", "gmail"),
        ("google_sheets_agent", "googlesheets"),
    ],
)
def test_a_target_and_its_integration_round_trip(target: str, integration_id: str | None) -> None:
    assert target_integration_id(target) == integration_id
    assert integration_target(integration_id) == target


def test_a_target_no_integration_runs_is_refused() -> None:
    with pytest.raises(ValueError, match="not the executor or an integration's agent"):
        target_integration_id("mcp_custom_agent")


def test_an_integration_with_no_subagent_runs_no_skill() -> None:
    with pytest.raises(ValueError, match="runs no subagent"):
        integration_target("no-such-integration")


def test_an_integration_whose_agent_config_turns_the_subagent_off_runs_no_skill() -> None:
    integration = SimpleNamespace(
        subagent_config=SimpleNamespace(has_subagent=False, agent_name="quiet_agent")
    )
    with (
        patch(f"{_MODULE}.get_integration_by_id", return_value=integration),
        pytest.raises(ValueError, match="runs no subagent"),
    ):
        integration_target("quiet")
