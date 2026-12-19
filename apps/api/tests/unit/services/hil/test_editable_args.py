"""An approval's edited args become the call's args only for a tool that takes edits."""

import json

import pytest

from app.models.workflow_models import DraftedWorkflow
from app.services.hil.editable_args import edited_args
from app.services.hil.errors import ApprovalArgsNotEditableError

_DRAFT = DraftedWorkflow.model_validate(
    {
        "title": "Morning digest",
        "prompt": "Summarize my unread email",
        "trigger_config": {"type": "schedule", "cron_expression": "0 9 * * *"},
        "delivery": "brief",
    }
)


def test_a_drafted_workflow_edit_is_stored_as_plain_json() -> None:
    args = edited_args("create_drafted_workflow", _DRAFT)

    assert type(args["delivery"]) is str
    assert args["delivery"] == "brief"
    assert json.loads(json.dumps(args)) == args
    assert DraftedWorkflow.model_validate(args) == _DRAFT


def test_fields_the_edit_left_unset_are_not_written_as_nulls() -> None:
    args = edited_args("create_drafted_workflow", _DRAFT)

    assert "icon" not in args
    assert "runs_only_when" not in args


@pytest.mark.parametrize("tool_name", ["GMAIL_SEND_EMAIL", "create_workflow"])
def test_a_tool_that_takes_no_edits_refuses_them_by_name(tool_name: str) -> None:
    with pytest.raises(ApprovalArgsNotEditableError, match=f"^{tool_name} ") as refused:
        edited_args(tool_name, _DRAFT)
    assert refused.value.status_code == 422
