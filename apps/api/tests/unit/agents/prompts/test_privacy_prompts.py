"""Chat states privacy facts from its static prompt, not from a lookup that can come back empty."""

import pytest

from app.agents.prompts.privacy_prompts import PRIVACY_FACTS
from app.agents.templates.agent_template import COMMS_PROMPT_BY_SOURCE
from app.constants.catalog import GAIA_KNOWLEDGE_PATH
from app.constants.chat import ConversationSource


@pytest.mark.parametrize("source", sorted(COMMS_PROMPT_BY_SOURCE))
def test_every_channel_carries_the_privacy_facts(source: ConversationSource) -> None:
    assert PRIVACY_FACTS in COMMS_PROMPT_BY_SOURCE[source]


def test_the_facts_are_the_whole_privacy_section_of_the_page_and_nothing_after_it() -> None:
    page = GAIA_KNOWLEDGE_PATH.read_text(encoding="utf-8")
    body = PRIVACY_FACTS.split("\n\n", 1)[1]

    assert body in page
    assert body.startswith("*Who can see your data")
    assert body.endswith("on a self-hosted server, ask whoever runs it.")


def test_the_facts_name_who_else_processes_email() -> None:
    assert "third-party AI model providers" in PRIVACY_FACTS
