"""The tools the executor is not bound to and loads by name when a task needs one.

Each was called in under 2% of executor runs (5,312 runs, 30 days to 2026-12-23) or only in
runs that are handed it, and a live test reached each at least as often as when it was bound.
The executor's prompt lists them from this table, and build_graph binds none.
"""

from typing import Final, NamedTuple

from app.constants.agents import PLAYBOOK_TOOL_NAMES, SUBAGENT_STEERING_TOOL_NAMES


class ToolGroup(NamedTuple):
    """Tools that are loaded together, and the need that calls for them."""

    need: str
    names: tuple[str, ...]


TOOLS_LOADED_BY_NAME: Final[tuple[ToolGroup, ...]] = (
    ToolGroup(
        "find, connect or disconnect an app",
        ("find_integrations", "connect_integration", "disconnect_integration"),
    ),
    ToolGroup(
        "change what starts a task, or start one when something happens in an app",
        ("start_task_when", "stop_starting_task", "find_events", "event_fields"),
    ),
    ToolGroup("run one of GAIA's tasks now, or delete tasks", ("run_task", "delete_tasks")),
    ToolGroup(
        "the user's standing instructions: read or change how GAIA behaves for them",
        ("get_user_instructions", "update_user_instructions"),
    ),
    ToolGroup("save or revise a learned skill", ("save_learned_skill", "update_skill")),
    ToolGroup("a researched report across many sources", ("deep_research",)),
    ToolGroup(
        "pair one of the user's own computers",
        ("add_device", "approve_device_pairing"),
    ),
    ToolGroup(
        "a spawned subagent that is still running (loaded for you when one starts)",
        SUBAGENT_STEERING_TOOL_NAMES,
    ),
    ToolGroup(
        "a task's playbook (loaded for you when a run is asked to decide on one)",
        PLAYBOOK_TOOL_NAMES,
    ),
)

TOOLS_LOADED_BY_NAME_RULES: Final = (
    "TOOLS YOU LOAD BY NAME\n"
    "- You already know these, but hold none of them yet. When a task needs one, load its whole "
    "line with one retrieve_tools(exact_tool_names=[...]), without searching first, then call "
    "it. Beside that load, make every other call you can already write.\n"
    + "\n".join(f"  - {group.need}: {', '.join(group.names)}" for group in TOOLS_LOADED_BY_NAME)
)
