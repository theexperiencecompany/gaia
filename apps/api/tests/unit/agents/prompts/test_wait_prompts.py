"""What every waiter kind is told once the user did what GAIA asked."""

from app.agents.prompts.wait_prompts import wait_met_entry
from app.constants.waits import WaitCondition


def test_the_entry_names_what_was_done_and_how_long_ago_it_was_asked() -> None:
    entry = wait_met_entry(WaitCondition.INTEGRATION_CONNECTED, "Gmail", "72h5m")

    assert entry.startswith("The user just connected Gmail. You asked them to do this 72h5m ago")
    assert "make the call for that action; never stop at describing it" in entry
