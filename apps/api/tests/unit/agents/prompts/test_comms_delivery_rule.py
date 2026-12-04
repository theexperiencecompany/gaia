"""Comms decides how urgently to tell a result from the situation, never from a word the user used."""

import pytest

from app.agents.prompts.comms_prompts import TASKS_ONLY_ADDENDUM
from app.agents.templates.agent_template import COMMS_PROMPT_BY_SOURCE

SITUATIONAL_SIGNALS = (
    "waiting on the result to act",
    "expires or is lost before their morning",
    "plainly up and in the middle of this now",
    "quiet hours in your context",
)
DEFAULT_RESPECTS_QUIET_HOURS = "the default respects them and the result waits for morning"
BANNED_KEYWORD_TRIGGERS = ("ASAP", "wake me", "urgent")


@pytest.mark.regression
@pytest.mark.parametrize("source", sorted(COMMS_PROMPT_BY_SOURCE))
def test_every_comms_prompt_sets_the_wake_from_the_situation_with_a_polite_default(
    source: str,
) -> None:
    """A task finishing at 1:40am the user is waiting on was held for morning: may_wake hung on a phrase."""
    prompt = COMMS_PROMPT_BY_SOURCE[source]

    for required in (*SITUATIONAL_SIGNALS, DEFAULT_RESPECTS_QUIET_HOURS):
        assert required in prompt


@pytest.mark.parametrize("source", sorted(COMMS_PROMPT_BY_SOURCE))
def test_the_wake_rule_names_no_trigger_words(source: str) -> None:
    prompt = COMMS_PROMPT_BY_SOURCE[source]
    rule = prompt[prompt.index("When they want to hear") :].split("\n", 1)[0]

    assert not [word for word in BANNED_KEYWORD_TRIGGERS if word.lower() in rule.lower()]


def test_the_tasks_only_comms_chooses_delivery_timing_too() -> None:
    assert "delivery_timing and may_wake do" in TASKS_ONLY_ADDENDUM
