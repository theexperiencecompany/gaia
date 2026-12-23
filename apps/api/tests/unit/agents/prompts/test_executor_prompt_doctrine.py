"""The executor prompt teaches activation for every integration, per-user MCP included."""

import re

import pytest

from app.agents.context.text import BACKGROUND_EXECUTION_BANNER
from app.agents.core.graph_builder.build_graph import EXECUTOR_INITIAL_TOOL_IDS
from app.agents.prompts.comms_prompts import EXECUTOR_AGENT_PROMPT
from app.agents.workspace.operational_docs import get_core
from app.templates.docstrings.browser_docs import BROWSER_OPEN


def _lines_containing(needle: str) -> list[str]:
    return [line.strip() for line in EXECUTOR_AGENT_PROMPT.splitlines() if needle in line.lower()]


@pytest.mark.unit
class TestExecutorPromptDoctrine:
    def test_no_handoff_is_taught(self) -> None:
        """The retired handoff tool, not browser_handoff, which hands the user a live browser."""
        assert [
            line for line in _lines_containing("handoff") if re.search(r"\bhandoff\b", line)
        ] == []

    def test_no_subagent_routing_id_survives(self) -> None:
        assert _lines_containing("subagent:") == []

    def test_no_join_tool_is_taught(self) -> None:
        assert _lines_containing("wait_for_subagents") == []
        assert _lines_containing("collect_subagent_results") == []

    def test_mcp_integrations_are_activated_like_any_other(self) -> None:
        mcp_lines = _lines_containing("mcp")
        assert mcp_lines
        assert any("activate" in line and "execute" in line for line in mcp_lines)

    def test_built_ins_are_activated(self) -> None:
        assert 'activate_integration("todos")' not in EXECUTOR_AGENT_PROMPT
        assert 'activate_integration("gaia_knowledge_guide")' in EXECUTOR_AGENT_PROMPT
        assert 'activate_integration("docgen")' in EXECUTOR_AGENT_PROMPT

    def test_background_outcomes_arrive_without_a_join_call(self) -> None:
        assert "arrive" in EXECUTOR_AGENT_PROMPT

    def test_teaches_activation_spawn_and_execute(self) -> None:
        for name in ("activate_integration", "spawn_subagent", "retrieve_tools", "execute"):
            assert name in EXECUTOR_AGENT_PROMPT

    def test_handoff_is_not_bound(self) -> None:
        assert "handoff" not in EXECUTOR_INITIAL_TOOL_IDS

    def test_a_direct_integration_tool_wins_over_the_browser(self) -> None:
        """Tool-available case: the action has a direct tool, so the browser waits."""
        browser_section = EXECUTOR_AGENT_PROMPT.split("BROWSER (the browser tools;", 1)[1]
        flattened = " ".join(browser_section.split())
        assert "before browser_open" in flattened
        assert "CONNECTED INTEGRATIONS" in flattened
        assert "activate_integration" in flattened
        assert "execute" in flattened

    def test_the_browser_stays_the_fallback_for_session_and_ui_work(self) -> None:
        """Browser-fallback case: no suitable tool, a live session, or an explicit ask."""
        browser_section = EXECUTOR_AGENT_PROMPT.split("BROWSER (the browser tools;", 1)[1]
        flattened = " ".join(browser_section.split())
        assert "no suitable direct tool" in flattened
        assert "session" in flattened
        assert "explicit browser request always opens the browser" in flattened

    def test_browser_open_teaches_the_same_order(self) -> None:
        flattened = " ".join(BROWSER_OPEN.split())
        assert "Before browser_open" in flattened
        assert "no suitable direct tool" in flattened
        assert "integration" in flattened

    @pytest.mark.parametrize(
        "text", [EXECUTOR_AGENT_PROMPT, BACKGROUND_EXECUTION_BANNER], ids=["prompt", "banner"]
    )
    def test_a_background_run_only_the_user_can_unblock_asks_them_with_ask_user(
        self, text: str
    ) -> None:
        """Two rules once said both 'write the question into canvas.md and stop' and 'ask_user'."""
        assert "ask_user" in text
        assert "canvas.md and stop" not in text
        assert "There is no user to ask" not in text


@pytest.mark.unit
@pytest.mark.parametrize("prompt", [EXECUTOR_AGENT_PROMPT, " ".join(get_core().split())])
def test_a_shared_mcp_tool_name_is_taught_as_prefixed_on_every_server(prompt: str) -> None:
    """Seen on this branch: the prompts said only the later server's tool was prefixed; the code prefixes both."""
    flattened = " ".join(prompt.split())
    assert "each one's tool carries its integration's name as a prefix" in flattened
    assert "the later" not in flattened
