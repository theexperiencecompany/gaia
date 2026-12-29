"""The tools the executor is not bound to and loads by name when a task needs one.

Each was called in under 2% of executor runs (30 days to 2026-12-23) or only in
runs that are handed it, and a live test reached each at least as often as when it was bound.
The executor's prompt lists them from this table, and build_graph binds none.
"""

from typing import Final, NamedTuple

from app.constants.agents import PLAYBOOK_TOOL_NAMES, SUBAGENT_STEERING_TOOL_NAMES
from app.constants.browser import BrowserTool

TRACKED_TODO_TOOL_NAMES: Final[tuple[str, ...]] = (
    "create_tracked_todo",
    "update_tracked_todo",
    "complete_tracked_todo",
    "list_tracked_todos",
    "search_todo_context",
)
TASK_PLAN_TOOL_NAMES: Final[tuple[str, ...]] = ("plan_tasks", "update_tasks")
ARTIFACT_TOOL_NAMES: Final[tuple[str, ...]] = ("create_artifact",)
BROWSER_ENTRY_TOOL_NAMES: Final[tuple[str, ...]] = (BrowserTool.OPEN,)
DEVICE_TOOL_NAMES: Final[tuple[str, ...]] = ("list_devices", "run_on_device")
WORKFLOW_TOOL_NAMES: Final[tuple[str, ...]] = (
    "create_workflow",
    "create_drafted_workflow",
    "edit_workflow",
    "pause_workflow",
    "resume_workflow",
    "execute_workflow",
    "list_workflows",
    "get_workflow",
    "search_triggers",
)
NOTIFICATION_TOOL_NAMES: Final[tuple[str, ...]] = (
    "get_notification_count",
    "get_notifications",
    "search_notifications",
    "mark_notifications_read",
    "send_notification",
    "get_notification_preferences",
    "update_notification_settings",
)
READ_BATCH_TOOL_NAMES: Final[tuple[str, ...]] = ("batch_read", "run_read_script")


class ToolGroup(NamedTuple):
    """Tools that are loaded together, and the need that calls for them."""

    need: str
    names: tuple[str, ...]


TOOLS_LOADED_BY_NAME: Final[tuple[ToolGroup, ...]] = (
    ToolGroup(
        "tracked todos (ongoing/deadline work with canvas.md/activity.md)",
        TRACKED_TODO_TOOL_NAMES,
    ),
    ToolGroup("multi-step scratch plan (5+ steps only)", TASK_PLAN_TOOL_NAMES),
    ToolGroup(
        "interactive artifact card (report, dashboard, plan, comparison, memo)",
        ARTIFACT_TOOL_NAMES,
    ),
    ToolGroup(
        "live browser (forms, login, bookings, UI clicks; no direct tool)",
        BROWSER_ENTRY_TOOL_NAMES,
    ),
    ToolGroup("run commands on paired devices", DEVICE_TOOL_NAMES),
    ToolGroup(
        "find, connect or disconnect an app",
        ("find_integrations", "connect_integration", "disconnect_integration"),
    ),
    ToolGroup(
        "wake tracked todo on external triggers",
        (
            "list_trigger_fields",
            "subscribe_todo_to_trigger",
            "unsubscribe_todo_from_trigger",
        ),
    ),
    ToolGroup(
        "standing instructions (read/update GAIA behavior)",
        ("get_user_instructions", "update_user_instructions"),
    ),
    ToolGroup("save or revise a learned skill", ("save_learned_skill", "update_skill")),
    ToolGroup(
        "workflows (create/edit/pause/resume/execute/list/get/triggers)",
        WORKFLOW_TOOL_NAMES,
    ),
    ToolGroup(
        "notifications (count/list/search/mark read/send/preferences)",
        NOTIFICATION_TOOL_NAMES,
    ),
    ToolGroup(
        "subscription details or account preferences",
        ("get_subscription_details", "update_preferences"),
    ),
    ToolGroup("weather/forecast for a city (never web_search_tool)", ("get_weather",)),
    ToolGroup("researched report across many sources", ("deep_research",)),
    ToolGroup(
        "pair a user's computer",
        ("add_device", "approve_device_pairing"),
    ),
    ToolGroup(
        "steer a running spawned subagent (auto-loaded)",
        SUBAGENT_STEERING_TOOL_NAMES,
    ),
    ToolGroup(
        "parallel read-only batch or cross-app read script",
        READ_BATCH_TOOL_NAMES,
    ),
    ToolGroup(
        "cross-app snapshot ('what's going on'/'catch me up')",
        ("gather_context",),
    ),
    ToolGroup(
        "workflow playbook (auto-loaded when deciding)",
        PLAYBOOK_TOOL_NAMES,
    ),
    ToolGroup("download a file from a URL into workspace", ("download",)),
    ToolGroup("search text inside uploaded conversation files", ("search_uploaded_files",)),
)

TOOLS_LOADED_BY_NAME_RULES: Final = (
    "TOOLS YOU LOAD BY NAME\n"
    "- If a tool below is already bound in your tool list, call it directly; otherwise load its "
    "whole line with one retrieve_tools(exact_tool_names=[...]), without searching first, then "
    "call it. Beside that load, make every other call you can already write.\n"
    + "\n".join(f"  - {group.need}: {', '.join(group.names)}" for group in TOOLS_LOADED_BY_NAME)
)
