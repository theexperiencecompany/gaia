"""The gated tools whose call the user may edit before approving it, and the model each edit is."""

from collections.abc import Mapping
from typing import Final, cast

from pydantic import BaseModel, JsonValue

from app.constants.workflows import CREATE_DRAFTED_WORKFLOW_TOOL
from app.models.workflow_models import DraftedWorkflow
from app.services.hil.errors import ApprovalArgsNotEditableError

#: The tool's own args model: an edit is held to exactly what the tool accepts.
EDITABLE_ARGS: Final[Mapping[str, type[BaseModel]]] = {
    CREATE_DRAFTED_WORKFLOW_TOOL: DraftedWorkflow,
}


def edited_args(tool_name: str, args: BaseModel) -> dict[str, JsonValue]:
    """Return the edit as the call's args; refuse it for a tool that takes no edits, or another tool's shape."""
    if EDITABLE_ARGS.get(tool_name) is not type(args):
        raise ApprovalArgsNotEditableError(tool_name)
    dumped = cast("dict[str, JsonValue]", args.model_dump(mode="json", exclude_none=True))
    return dumped
