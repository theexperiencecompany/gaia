"""Chat states privacy facts from its static prompt, not from a lookup that can come back empty."""

import pytest

from app.agents.prompts.privacy_prompts import PRIVACY_FACTS
from app.agents.templates.agent_template import COMMS_PROMPT_BY_SOURCE
from app.constants.chat import ConversationSource


@pytest.mark.parametrize("source", sorted(COMMS_PROMPT_BY_SOURCE))
def test_every_channel_carries_the_privacy_facts(source: ConversationSource) -> None:
    assert PRIVACY_FACTS in COMMS_PROMPT_BY_SOURCE[source]


def test_the_facts_name_who_else_processes_email() -> None:
    assert "third-party AI model providers" in PRIVACY_FACTS


def test_the_no_reading_promise_is_limited_to_google_data() -> None:
    assert "That promise covers Google data only." in PRIVACY_FACTS
