"""The public creator card of a workflow, with the system -> "GAIA Team" convention.

Keep this in sync with the frontend helper at apps/web/src/features/workflows/utils/creator.ts,
which recognises GAIA's own templates by the creator id SYSTEM_CREATOR_ID.
"""

from app.models.workflow_models import PublicWorkflowRow, WorkflowCreator

#: The creator id a GAIA template's card carries, which the web reads as GAIA Team.
SYSTEM_CREATOR_ID = "system"
SYSTEM_CREATOR_NAME = "GAIA Team"
UNKNOWN_CREATOR_NAME = "Unknown"


def format_creator(row: PublicWorkflowRow) -> WorkflowCreator:
    """Build the public creator card: GAIA Team for a system-owned workflow, else its joined creator.

    A creator with no users row (none recorded, or a deleted account) reads as UNKNOWN_CREATOR_NAME.
    The card is public, so a person's account id is never on it.
    """
    if row.user_id is None:
        return {"id": SYSTEM_CREATOR_ID, "name": SYSTEM_CREATOR_NAME, "avatar": None}
    info = row.creator_info
    return {
        "id": None,
        "name": info.name if info and info.name else UNKNOWN_CREATOR_NAME,
        "avatar": info.picture if info else None,
    }
