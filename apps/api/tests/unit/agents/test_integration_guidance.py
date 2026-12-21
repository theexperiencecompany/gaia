"""The agent's integration guidance has one source: the gaia-integrations skill.

The executor manages integrations through find_integrations / activate_integration /
connect_integration / disconnect_integration. These tests keep every prompt, doc and
skill text the agent reads free of retired tool names, keep connectability questions
out of the product-docs agent's remit, and keep the skill loadable.
"""

from pathlib import Path
import re

import pytest

import app
from app.agents.core.subagents.builtin_subagents import BUILTIN_SUBAGENTS
from app.agents.prompts import comms_prompts
from app.agents.workspace.skill_loader import load_builtin_skills

APP_ROOT = Path(app.__file__).parent
GUIDANCE_ROOTS = (
    APP_ROOT / "agents" / "prompts",
    APP_ROOT / "agents" / "workspace",
    APP_ROOT / "agents" / "skills",
    APP_ROOT / "agents" / "context",
    APP_ROOT / "templates",
)
GUIDANCE_SUFFIXES = {".py", ".md", ".txt", ".html"}
RETIRED_TOOLS = (
    "list_integrations",
    "suggest_integrations",
    "check_integrations_status",
    "add_custom_mcp_server",
    "find_integration",
)
KNOWLEDGE_GUIDE_ID = "gaia_knowledge_guide"
INTEGRATIONS_SKILL = "gaia-integrations"


def _guidance_files() -> list[Path]:
    return sorted(
        path
        for root in GUIDANCE_ROOTS
        for path in root.rglob("*")
        if path.is_file() and path.suffix in GUIDANCE_SUFFIXES
    )


def _knowledge_guide_routing_line() -> str:
    """Return the executor prompt line that routes GAIA questions to the knowledge guide."""
    lines = [
        line
        for line in comms_prompts.EXECUTOR_AGENT_PROMPT.splitlines()
        if "about GAIA itself" in line and KNOWLEDGE_GUIDE_ID in line
    ]
    assert len(lines) == 1
    return lines[0]


@pytest.mark.parametrize("tool_name", RETIRED_TOOLS)
def test_retired_integration_tool_is_not_referenced_in_agent_text(tool_name: str) -> None:
    pattern = re.compile(rf"\b{tool_name}\b")
    offenders = [
        str(path.relative_to(APP_ROOT))
        for path in _guidance_files()
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_executor_knowledge_guide_routing_excludes_connectability() -> None:
    line = _knowledge_guide_routing_line()

    assert "find_integrations" in line
    assert "connect_integration" in line


def test_knowledge_guide_subagent_does_not_claim_integrations() -> None:
    guide = next(s for s in BUILTIN_SUBAGENTS if s.id == KNOWLEDGE_GUIDE_ID)

    assert "integrations" not in (guide.config.domain or "")


def test_executor_prompt_points_to_the_integrations_skill() -> None:
    assert INTEGRATIONS_SKILL in comms_prompts.EXECUTOR_AGENT_PROMPT


def test_gaia_integrations_skill_loads_for_the_executor() -> None:
    skill = {s.slug: s for s in load_builtin_skills()}[INTEGRATIONS_SKILL]

    assert skill.name == INTEGRATIONS_SKILL
    assert skill.target == "executor"
    assert skill.subagent_id == "executor"
    assert skill.description.strip()
