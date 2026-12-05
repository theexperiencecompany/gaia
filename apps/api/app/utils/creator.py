"""The public creator card of a workflow, with the system -> "GAIA Team" convention.

Keep this in sync with the frontend helper at apps/web/src/features/workflows/utils/creator.ts,
which recognises GAIA's own templates by the creator id SYSTEM_USER_ID.
"""

from app.constants.vfs import SYSTEM_USER_ID
from app.models.workflow_models import PublicWorkflowRow, WorkflowCreator

SYSTEM_CREATOR_NAME = "GAIA Team"
UNKNOWN_CREATOR_NAME = "Unknown"


def format_creator(row: PublicWorkflowRow) -> WorkflowCreator:
    """Build the public creator card: GAIA Team for a system-owned workflow, else its joined creator.

    A creator with no users row (none recorded, or a deleted account) reads as UNKNOWN_CREATOR_NAME.
    """
    if row.user_id == SYSTEM_USER_ID:
        return {"id": SYSTEM_USER_ID, "name": SYSTEM_CREATOR_NAME, "avatar": None}
    info = row.creator_info
    return {
        "id": row.created_by,
        "name": info.name if info and info.name else UNKNOWN_CREATOR_NAME,
        "avatar": info.picture if info else None,
    }
