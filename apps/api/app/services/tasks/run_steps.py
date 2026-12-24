"""What a run did, step by step, in the words the chat uses for the same tools."""

from collections.abc import Sequence
from itertools import groupby

from app.constants.agents import (
    PLAYBOOK_TOOL_NAMES,
    PLAYBOOK_UNPICKABLE_TOOLS,
)
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.general import FINISH_TASK_NAME
from app.constants.tool_labels import humanize_tool_name
from app.models.workflow_execution_models import RecordedCall
from app.schemas.tasks import TaskRunCall

#: GAIA finding its way (its tools, its plan, its own notes): nothing of it is about the task.
_ITS_OWN_BUSINESS = (
    frozenset(
        {
            FINISH_TASK_NAME,
            "event_fields",
            "get_task",
            "get_tool_schema",
            "plan_steps",
            "read_manual",
            "update_steps",
        }
    )
    | frozenset(PLAYBOOK_TOOL_NAMES)
    | (PLAYBOOK_UNPICKABLE_TOOLS - {ACTIVATE_INTEGRATION_TOOL_NAME, "spawn_subagent"})
)
_FILE_TOOLS = frozenset({"read", "write", "edit"})
_NOTES_FOLDER = "/workspace/gaia-tasks/"
#: The argument every file tool names its file by.
_PATH = "path"


def steps_of(trace: Sequence[RecordedCall]) -> list[TaskRunCall]:
    """Return what a run did for the task, the same step several times in a row said once."""
    steps = [
        TaskRunCall(
            app=call.tool_category or None,
            label=humanize_tool_name(call.tool_name, call.tool_category),
            failed=call.failed,
        )
        for call in trace
        if not _is_its_own_business(call)
    ]
    return [step for step, _ in groupby(steps)]


def _is_its_own_business(call: RecordedCall) -> bool:
    if call.tool_name in _FILE_TOOLS:
        path = call.args.get(_PATH)
        return isinstance(path, str) and path.startswith(_NOTES_FOLDER)
    return call.tool_name in _ITS_OWN_BUSINESS
