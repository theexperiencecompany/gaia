"""The public creator card of a workflow, with the system -> "GAIA Team" convention.

Keep this in sync with the frontend helper at apps/web/src/features/workflows/utils/creator.ts.
"""

from app.constants.vfs import SYSTEM_USER_ID
from app.models.workflow_models import PublicWorkflowRow, WorkflowCreator

SYSTEM_CREATOR_NAME = "GAIA Team"
UNKNOWN_CREATOR_NAME = "Unknown"


def format_creator(
    row: PublicWorkflowRow,
    *,
    default_name: str | None = None,
) -> WorkflowCreator:
    """Build the public-facing creator dict from a public-workflow row and its hydrated creator_info.

    Falls back to SYSTEM_CREATOR_NAME when the creator id is "system" (or default_name is set), else UNKNOWN_CREATOR_NAME.
    """
    info = row.creator_info[0] if row.creator_info else None
    creator_id = row.created_by

    if default_name is not None:
        fallback_name = default_name
    elif creator_id == SYSTEM_USER_ID:
        fallback_name = SYSTEM_CREATOR_NAME
    else:
        fallback_name = UNKNOWN_CREATOR_NAME

    return {
        "id": creator_id,
        "name": info.name if info and info.name else fallback_name,
        "avatar": info.picture if info else None,
    }
