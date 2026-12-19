"""What every waiter kind is told once the user did what GAIA asked."""

import pytest

from app.agents.prompts.wait_prompts import wait_met_entry
from app.constants.waits import WaitCondition


@pytest.mark.parametrize(
    ("condition", "opening"),
    [
        (WaitCondition.INTEGRATION_CONNECTED, "The user just connected Gmail."),
        (
            WaitCondition.WORKFLOW_TRIGGER_CONFIGURED,
            'The user just finished setting up the trigger of the workflow "Gmail".',
        ),
    ],
)
def test_the_entry_names_what_was_done_and_how_long_ago_it_was_asked(
    condition: WaitCondition, opening: str
) -> None:
    entry = wait_met_entry(condition, "Gmail", "72h5m")

    assert entry.startswith(f"{opening} You asked them to do this 72h5m ago")
    assert "make the call for that action and let the approval check ask the user" in entry
    assert "unless the system instructions say approval prompts are off" in entry
