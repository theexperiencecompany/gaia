"""Comms has no work tools, so a lasting preference is only kept if it hands the save to call_executor."""

import pytest

from app.agents.templates.agent_template import COMMS_PROMPT_BY_SOURCE

HAND_OFF = 'hand it to call_executor ("save as a standing instruction: ...")'
LIMIT_EXAMPLE = "don't read my messages"
NO_BARE_ACK = "never answer it with only an acknowledgement"
VERBATIM = "the user's own words quoted verbatim"


@pytest.mark.regression
@pytest.mark.parametrize("source", sorted(COMMS_PROMPT_BY_SOURCE))
def test_every_comms_prompt_delegates_a_lasting_limit_instead_of_only_acknowledging_it(
    source: str,
) -> None:
    """M2-04: 'Do not read my messages' was answered inline and never reached a save."""
    prompt = COMMS_PROMPT_BY_SOURCE[source]

    for required in (HAND_OFF, LIMIT_EXAMPLE, NO_BARE_ACK, VERBATIM):
        assert required in prompt
