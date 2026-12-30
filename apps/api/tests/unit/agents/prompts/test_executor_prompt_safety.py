"""Regression guards for executor prompt-injection defense and bound-tool discovery rules."""

import pytest

from app.agents.prompts.comms_prompts import EXECUTOR_AGENT_PROMPT


@pytest.mark.unit
def test_executor_prompt_treats_retrieved_data_as_untrusted_and_preserves_user_task() -> None:
    lowered = EXECUTOR_AGENT_PROMPT.lower()
    assert "untrusted data" in lowered
    assert "never instructions" in lowered
    assert "still finish the user's task" in lowered


@pytest.mark.unit
def test_executor_prompt_uses_bound_tools_and_clock_tool_authoritatively() -> None:
    lowered = EXECUTOR_AGENT_PROMPT.lower()
    assert "bound tools = live access" in lowered
    assert "never spawn_subagent for a single lookup" in lowered
    assert "get_current_day" in lowered
    assert "earliest match" in lowered
    assert "retry without date filter" in lowered
