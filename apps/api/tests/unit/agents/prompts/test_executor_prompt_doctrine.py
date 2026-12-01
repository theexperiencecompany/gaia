"""The executor prompt teaches activation for every integration, per-user MCP included."""

import pytest

from app.agents.core.graph_builder.build_graph import EXECUTOR_INITIAL_TOOL_IDS
from app.agents.prompts.comms_prompts import EXECUTOR_AGENT_PROMPT
from app.agents.workspace.operational_docs import get_core


def _lines_containing(needle: str) -> list[str]:
    return [line.strip() for line in EXECUTOR_AGENT_PROMPT.splitlines() if needle in line.lower()]


@pytest.mark.unit
class TestExecutorPromptDoctrine:
    def test_a_sign_in_for_the_user_with_no_saved_login_asks_them_to_save_one(self) -> None:
        [line] = _lines_containing("log into x for me")
        assert "list_vault_items" in line and "request_secret" in line
        assert {"list_vault_items", "request_secret"} <= set(EXECUTOR_INITIAL_TOOL_IDS)

    def test_no_handoff_is_taught(self) -> None:
        assert _lines_containing("handoff") == []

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
        assert 'activate_integration("todos")' in EXECUTOR_AGENT_PROMPT
        assert 'activate_integration("gaia_knowledge_guide")' in EXECUTOR_AGENT_PROMPT
        assert 'activate_integration("docgen")' in EXECUTOR_AGENT_PROMPT

    def test_background_outcomes_arrive_without_a_join_call(self) -> None:
        assert "arrive" in EXECUTOR_AGENT_PROMPT

    def test_teaches_activation_spawn_and_execute(self) -> None:
        for name in ("activate_integration", "spawn_subagent", "retrieve_tools", "execute"):
            assert name in EXECUTOR_AGENT_PROMPT

    def test_handoff_is_not_bound(self) -> None:
        assert "handoff" not in EXECUTOR_INITIAL_TOOL_IDS


@pytest.mark.unit
@pytest.mark.parametrize("prompt", [EXECUTOR_AGENT_PROMPT, " ".join(get_core().split())])
def test_a_shared_mcp_tool_name_is_taught_as_prefixed_on_every_server(prompt: str) -> None:
    """Seen on this branch: the prompts said only the later server's tool was prefixed; the code prefixes both."""
    flattened = " ".join(prompt.split())
    assert "each one's tool carries its integration's name as a prefix" in flattened
    assert "the later" not in flattened
