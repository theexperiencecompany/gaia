"""Shared tool runtime configuration for agent and child-agent execution."""

from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from typing import TypedDict

from app.agents.tools.core.retrieval import get_retrieve_tools_function
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.general import FINISH_TASK_NAME
from app.override.langgraph_bigtool.agent_config import ToolRetrievalConfig


@dataclass(slots=True)
class ToolRuntimeConfig:
    """Tool runtime behavior shared by parent and spawned child execution.

    - `initial_tool_names`: regular tools bound immediately (e.g. read, bash)
    - `enable_retrieve_tools`: whether retrieve_tools should be available
    - `include_subagents_in_retrieve`: retrieve_tools discovery scope toggle
    """

    initial_tool_names: list[str] = field(default_factory=list)
    enable_retrieve_tools: bool = True
    include_subagents_in_retrieve: bool = False


class CreateAgentToolKwargs(TypedDict):
    """The tool keyword arguments create_agent takes, merged into its call kwargs."""

    tools_config: ToolRetrievalConfig


def build_create_agent_tool_kwargs(
    tool_runtime_config: ToolRuntimeConfig,
    *,
    tool_space: str,
    bindable_tool_names: AbstractSet[str] | None = None,
) -> CreateAgentToolKwargs:
    """Build create_agent tool config from shared tool runtime config.

    `bindable_tool_names` is the set of tools the agent's graph can actually bind
    (its scoped registry). Pass it for scoped agents so retrieve_tools validates
    binding against what the graph honors; leave None for full-registry agents.
    """
    tool_config = ToolRetrievalConfig(initial_tool_ids=tool_runtime_config.initial_tool_names)
    if not tool_runtime_config.enable_retrieve_tools:
        return {"tools_config": replace(tool_config, disable_retrieve_tools=True)}
    return {
        "tools_config": replace(
            tool_config,
            retrieve_tools_coroutine=get_retrieve_tools_function(
                tool_space=tool_space,
                include_subagents=tool_runtime_config.include_subagents_in_retrieve,
                bindable_tool_names=bindable_tool_names,
            ),
        )
    }


def build_executor_child_tool_runtime_config() -> ToolRuntimeConfig:
    """Build child tool runtime config for executor-spawned subagents."""
    # retrieve_tools hands back integration tools as docs to run via execute, so it always binds.
    # activate_integration loads the integration a spawn's own slice needs into its context.
    return ToolRuntimeConfig(
        initial_tool_names=[
            "read",
            "bash",
            "query_json",
            "grep",
            "execute",
            "get_tool_schema",
            ACTIVATE_INTEGRATION_TOOL_NAME,
            FINISH_TASK_NAME,
        ],
        enable_retrieve_tools=True,
        include_subagents_in_retrieve=False,
    )
