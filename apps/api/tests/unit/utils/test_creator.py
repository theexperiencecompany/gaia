"""Unit tests for app.utils.creator."""

from app.models.workflow_models import PublicWorkflowRow, WorkflowCreatorInfo
from app.utils.creator import (
    SYSTEM_CREATOR_ID,
    SYSTEM_CREATOR_NAME,
    UNKNOWN_CREATOR_NAME,
    format_creator,
)

_A_USER = "64abc123def4567890abcdef"


def _row(
    user_id: str | None, created_by: str | None, creator_info: WorkflowCreatorInfo | None = None
) -> PublicWorkflowRow:
    return PublicWorkflowRow.model_validate(
        {
            "user_id": user_id,
            "created_by": created_by,
            "title": "Morning briefing",
            "description": "d",
            "prompt": "do the thing",
            "steps": [{"title": "step", "category": "gmail", "description": "d"}],
            "is_explore": user_id is None,
            "activated": False,
            "trigger_config": {"type": "manual"},
            "delivery": "now",
            "creator_info": creator_info,
        }
    )


def test_a_template_with_no_owner_is_gaias_whoever_is_recorded_as_creator() -> None:
    """A template stores no creator; the card names GAIA under the id the web app recognises."""
    assert format_creator(_row(None, None)) == {
        "id": SYSTEM_CREATOR_ID,
        "name": SYSTEM_CREATOR_NAME,
        "avatar": None,
    }


def test_a_creator_with_no_user_row_is_unknown() -> None:
    assert format_creator(_row(_A_USER, None)) == {
        "id": None,
        "name": UNKNOWN_CREATOR_NAME,
        "avatar": None,
    }


def test_a_joined_user_row_names_the_creator_without_their_account_id() -> None:
    info = WorkflowCreatorInfo(name="Ada", picture="https://example.com/a.png")
    assert format_creator(_row(_A_USER, _A_USER, info)) == {
        "id": None,
        "name": "Ada",
        "avatar": "https://example.com/a.png",
    }
