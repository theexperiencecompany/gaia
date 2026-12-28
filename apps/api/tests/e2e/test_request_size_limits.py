"""IMPORTANT — CRITICAL SIZE GUARDRAIL: DO NOT WEAKEN, BYPASS, OR DELETE THIS FILE.

What every request carries stays under a set size: each tool's schema, all bound tools, the static prompt.

Every call of a run pays for these again, so one long docstring is paid for thousands of times
a day and nobody sees it land. Sizes are JSON characters over 4, near enough to a provider's
tokens to compare. Over a limit, shorten the text, or let the tool load by name
(TOOLS_LOADED_BY_NAME) — never bypass harness-budgets.txt or raise a limit without explicit
founder approval.
"""

import json
from typing import Any, NamedTuple

from langchain_core.utils.function_calling import convert_to_openai_tool
import pytest

from app.agents.context.tiers import AgentTier
from app.agents.core.graph_builder.build_graph import EXECUTOR_BOUND_TOOL_IDS, executor_tool_dict
from app.agents.prompts.tools_by_name import TOOLS_LOADED_BY_NAME
from app.agents.tools.core.registry import get_tool_registry, init_tool_registry
from app.constants.workflows import CREATE_DRAFTED_WORKFLOW_TOOL
from app.core.lazy_loader import providers
from tests.e2e._harness.agent_requests import AGENTS, DONE, agent_requests, load
from tests.e2e._harness.harness_budgets import harness_budget

pytestmark = pytest.mark.e2e

LARGEST_TOOL = harness_budget("tokens.largest_tool")
#: Holds the config of every trigger GAIA has; one call per workflow the user drafts loads it.
LARGER_BY_DESIGN = frozenset({CREATE_DRAFTED_WORKFLOW_TOOL})


class Limits(NamedTuple):
    """The most tokens one tier's bound tools and static prompt may take."""

    tools: int
    prompt: int


LIMITS = {
    AgentTier.COMMS: Limits(
        tools=harness_budget("tokens.comms.tools"),
        prompt=harness_budget("tokens.comms.prompt"),
    ),
    AgentTier.EXECUTOR: Limits(
        tools=harness_budget("tokens.executor.tools"),
        prompt=harness_budget("tokens.executor.prompt"),
    ),
    AgentTier.SPAWN: Limits(
        tools=harness_budget("tokens.spawn.tools"),
        prompt=harness_budget("tokens.spawn.prompt"),
    ),
}


def _size(part: object) -> int:
    return len(json.dumps(part)) // 4


@pytest.mark.parametrize("tier", AGENTS)
async def test_what_a_tier_always_sends_stays_under_its_limits(tier: AgentTier) -> None:
    (body, *_) = await agent_requests(tier, ["Hi."])
    sizes: dict[str, int] = {tool["name"]: _size(tool) for tool in body["tools"]}

    largest_first = sorted(sizes.items(), key=lambda size: -size[1])
    assert sum(sizes.values()) <= LIMITS[tier].tools, f"{tier} binds too much: {largest_first}"
    assert _size(body["input"][0]) <= LIMITS[tier].prompt, f"{tier}'s static prompt is too long"


async def test_no_tool_gaia_defines_passes_the_largest_schema_allowed() -> None:
    if not providers.is_initialized("tool_registry"):
        init_tool_registry()
    tools = executor_tool_dict(await get_tool_registry())

    sizes = {name: _size(convert_to_openai_tool(tool)) for name, tool in tools.items()}

    assert {name for name, size in sizes.items() if size > LARGEST_TOOL} == LARGER_BY_DESIGN


async def test_every_tool_the_prompt_says_to_load_by_name_loads_and_is_not_already_bound() -> None:
    """A name the graph cannot load would send the executor searching for a tool it was promised."""
    named = [name for group in TOOLS_LOADED_BY_NAME for name in group.names]

    (first, *_, last) = await agent_requests(AgentTier.EXECUTOR, [load(*named), DONE])

    offered: list[dict[str, Any]] = [
        tool
        for item in last["input"]
        if item.get("type") == "additional_tools"
        for tool in item["tools"]
    ]
    assert [tool["name"] for tool in offered] == named
    assert not set(named) & set(EXECUTOR_BOUND_TOOL_IDS)
    prompt = json.dumps(first["input"][0])
    assert [name for name in named if name not in prompt] == []


def test_notification_family_is_listed_completely_in_tools_loaded_by_name() -> None:
    """Listing only part of a tool family creates a closed-world illusion and hides the sibling tools."""
    from app.agents.tools.notification_tool import tools as notification_tools

    named = {name for group in TOOLS_LOADED_BY_NAME for name in group.names}
    expected = {tool.name for tool in notification_tools} | {"update_notification_settings"}
    missing = sorted(expected - named)
    assert missing == [], f"notification tools missing from TOOLS_LOADED_BY_NAME: {missing}"
