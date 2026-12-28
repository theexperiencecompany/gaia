"""A stored document refuses the states its table's CHECKs and keys refuse.

Found by tests/contracts/postgres/test_repository_properties.py: each model accepted a state the
table then rejected (or read back as another), so the write failed in the database, or the read
returned a document that differed from the one written.
"""

from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
import pytest

from app.agents.skills.models import Skill
from app.constants.workflows import WorkflowDelivery
from app.models.integration_models import (
    Integration,
    IntegrationAccount,
    StoredIntegrationTool,
    UserIntegrationDocument,
)
from app.models.notification.notification_models import (
    ChannelDeliveryStatus,
    NotificationContent,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
)
from app.models.reminder_models import ReminderDocument
from app.models.short_link_models import DeletedTarget, ShortLinkTargetType
from app.models.todo_models import InboxDeskState, SubTask, TodoDocument
from app.models.workflow_execution_models import WorkflowExecutionDocument
from app.models.workflow_models import WorkflowDocument, WorkflowStep
from tests.connector_factories import make_connector_doc, make_connector_spec
from tests.helpers import value_error_match

NOW = datetime(2026, 1, 1, tzinfo=UTC)
OWNER = "6b186d3621a7b3e563cbd586"


def _workflow(**fields: Any) -> WorkflowDocument:
    return WorkflowDocument.model_validate(
        {
            "user_id": OWNER,
            "title": "t",
            "description": "d",
            "trigger_config": {"type": "manual"},
            "steps": [],
            "delivery": WorkflowDelivery.NOW,
            **fields,
        }
    )


def _execution(**fields: Any) -> WorkflowExecutionDocument:
    return WorkflowExecutionDocument.model_validate(
        {
            "execution_id": "e",
            "workflow_id": "w",
            "user_id": OWNER,
            "status": "running",
            "started_at": NOW,
            **fields,
        }
    )


def _notification(**fields: Any) -> NotificationRecord:
    request = NotificationRequest(
        id="n1",
        user_id=OWNER,
        source=NotificationSourceEnum.AI_AGENT,
        content=NotificationContent(title="t", body="b"),
        created_at=NOW,
    )
    return NotificationRecord.model_validate(
        {
            "id": "n1",
            "user_id": OWNER,
            "created_at": NOW,
            "original_request": request,
            **fields,
        }
    )


def _step(step_id: str) -> WorkflowStep:
    return WorkflowStep(id=step_id, title="t", description="d", category="general")


def test_a_todo_is_completed_exactly_when_it_has_a_completion_time() -> None:
    together = value_error_match("completed and completed_at are set together")
    with pytest.raises(ValidationError, match=together):
        TodoDocument(user_id=OWNER, title="t", completed=True)
    with pytest.raises(ValidationError, match=together):
        TodoDocument(user_id=OWNER, title="t", completed_at=NOW)
    assert TodoDocument(user_id=OWNER, title="t", completed=True, completed_at=NOW).completed


def test_a_todo_pause_time_needs_a_pause_reason() -> None:
    with pytest.raises(
        ValidationError,
        match=value_error_match("paused_at belongs to a system pause with a pause_reason"),
    ):
        TodoDocument(user_id=OWNER, title="t", paused_at=NOW)


def test_a_todo_lists_each_subtask_once() -> None:
    twice = [SubTask(id="a", title="x"), SubTask(id="a", title="y")]
    with pytest.raises(
        ValidationError,
        match=value_error_match("a todo lists each subtask and each watch once, by id"),
    ):
        TodoDocument(user_id=OWNER, title="t", subtasks=twice)


def test_a_subtask_made_without_an_id_is_given_one() -> None:
    assert SubTask(title="x").id


def test_an_inbox_desk_with_no_progress_is_no_desk() -> None:
    assert TodoDocument(user_id=OWNER, title="t", inbox_desk=InboxDeskState()).inbox_desk is None


def test_a_reminder_pause_time_belongs_to_a_paused_reminder() -> None:
    fields: dict[str, Any] = {
        "user_id": OWNER,
        "payload": {"title": "x", "body": "y"},
        "paused_at": NOW,
    }
    with pytest.raises(
        ValidationError,
        match=value_error_match("paused_at is set only while the reminder is paused"),
    ):
        ReminderDocument.model_validate(fields)
    assert ReminderDocument.model_validate({**fields, "status": "paused"}).paused_at == NOW


def test_a_workflow_that_is_on_has_no_deactivation_time() -> None:
    with pytest.raises(ValidationError):
        _workflow(activated=True, deactivated_at=NOW)


def test_an_explore_template_is_never_activated() -> None:
    with pytest.raises(ValidationError):
        _workflow(is_explore=True, activated=True)


def test_only_an_explore_template_has_no_owner() -> None:
    with pytest.raises(ValidationError):
        _workflow(user_id=None)
    assert _workflow(user_id=None, is_explore=True, activated=False).user_id is None


def test_a_workflow_lists_each_step_once() -> None:
    with pytest.raises(ValidationError):
        _workflow(steps=[_step("s1"), _step("s1")])


def test_a_workflow_names_only_a_registered_trigger() -> None:
    with pytest.raises(ValidationError):
        _workflow(trigger_config={"type": "integration", "trigger_name": "no_such_trigger"})


def test_a_run_has_no_completion_time_exactly_while_it_runs() -> None:
    with pytest.raises(
        ValidationError,
        match=value_error_match("a run has no completed_at exactly while it is running"),
    ):
        _execution(status="running", completed_at=NOW)
    with pytest.raises(
        ValidationError,
        match=value_error_match("a run has no completed_at exactly while it is running"),
    ):
        _execution(status="success")


def test_a_run_has_an_end_reason_exactly_when_it_neither_runs_nor_succeeded() -> None:
    reason = "a run has an end_reason exactly when it neither runs nor succeeded"
    with pytest.raises(ValidationError, match=value_error_match(reason)):
        _execution(status="success", completed_at=NOW, end_reason="agent_error")
    with pytest.raises(ValidationError, match=value_error_match(reason)):
        _execution(status="failed", completed_at=NOW)


def test_a_skip_reason_belongs_to_a_skipped_run_and_only_to_one() -> None:
    reason = "a skip reason belongs to a skipped run, and only to one"
    with pytest.raises(ValidationError, match=value_error_match(reason)):
        _execution(status="failed", completed_at=NOW, end_reason="overlapped")
    with pytest.raises(ValidationError, match=value_error_match(reason)):
        _execution(status="skipped", completed_at=NOW, end_reason="agent_error")


def test_a_run_is_stopped_exactly_when_the_user_stopped_it() -> None:
    reason = "a run is stopped exactly when the user stopped it"
    with pytest.raises(ValidationError, match=value_error_match(reason)):
        _execution(status="failed", completed_at=NOW, end_reason="stopped_by_user")
    with pytest.raises(ValidationError, match=value_error_match(reason)):
        _execution(status="stopped", completed_at=NOW, end_reason="agent_error")


def test_a_skipped_run_ends_when_it_started() -> None:
    with pytest.raises(
        ValidationError,
        match=value_error_match("a skipped run never ran, so it ends when it started"),
    ):
        _execution(
            status="skipped",
            completed_at=datetime(2026, 1, 2, tzinfo=UTC),
            end_reason="overlapped",
        )


def test_a_run_names_one_of_the_trigger_kinds() -> None:
    with pytest.raises(ValidationError):
        _execution(trigger_type="gmail_new_message")


def test_a_deleted_target_keeps_a_path_only_for_a_workspace_file() -> None:
    with pytest.raises(
        ValidationError, match=value_error_match("only a workspace file keeps a path")
    ):
        DeletedTarget(type=ShortLinkTargetType.BRIEFING, path="a.txt")
    assert DeletedTarget(type=ShortLinkTargetType.WORKSPACE_FILE, path="a.txt").path == "a.txt"


def test_a_notification_carries_the_request_it_stores() -> None:
    with pytest.raises(
        ValidationError,
        match=value_error_match("the stored request carries the record's id, owner and time"),
    ):
        _notification(id="another")


def test_a_notification_holds_one_status_per_channel_in_channel_order() -> None:
    delivered = ChannelDeliveryStatus(channel_type="push", status=NotificationStatus.DELIVERED)
    other = ChannelDeliveryStatus(channel_type="conversation", status=NotificationStatus.DELIVERED)
    with pytest.raises(
        ValidationError,
        match=value_error_match("a notification holds one delivery status per channel"),
    ):
        _notification(channels=[delivered, delivered])
    kept = _notification(channels=[delivered, other]).channels
    assert [channel.channel_type for channel in kept] == ["conversation", "push"]


def test_an_account_appears_once_on_a_user_integration() -> None:
    first = IntegrationAccount(id="a1", connected_account_id="c1", label="one")
    again = IntegrationAccount(id="a1", connected_account_id="c2", label="two")
    same_provider = IntegrationAccount(id="a2", connected_account_id="c1", label="three")
    for accounts in ([first, again], [first, same_provider]):
        with pytest.raises(
            ValidationError,
            match=value_error_match("an account appears once, by its id and by the provider's"),
        ):
            UserIntegrationDocument(user_id=OWNER, integration_id="gmail", accounts=accounts)


def test_an_integration_lists_each_tool_once() -> None:
    twice = [StoredIntegrationTool(name="read"), StoredIntegrationTool(name="read")]
    with pytest.raises(
        ValidationError, match=value_error_match("an integration lists each tool once, by name")
    ):
        Integration(
            integration_id="i",
            name="n",
            description="d",
            category="c",
            managed_by="internal",
            tools=twice,
        )


def test_a_skill_targets_an_integration_that_runs_a_subagent() -> None:
    fields: dict[str, Any] = {
        "id": "s",
        "user_id": OWNER,
        "name": "n",
        "description": "d",
        "vfs_path": "p",
        "source": "github",
        "installed_at": NOW,
        "updated_at": NOW,
    }
    with pytest.raises(ValidationError):
        Skill.model_validate({**fields, "integration_id": "no_such_integration"})
    assert Skill.model_validate(fields).target


@pytest.mark.parametrize(
    "changed",
    [
        pytest.param({"connector_config": None}, id="a connector with no spec"),
        pytest.param({"managed_by": "mcp"}, id="a spec on another kind of integration"),
        pytest.param({"source": "platform"}, id="a spec on a platform integration's row"),
    ],
)
def test_a_spec_is_stored_exactly_on_a_custom_connector(changed: dict[str, object]) -> None:
    connector = make_connector_doc("conn-1", OWNER, make_connector_spec("rest")).model_dump()

    assert Integration.model_validate(connector).connector_config is not None
    with pytest.raises(
        ValidationError,
        match=value_error_match("a custom connector carries its spec, and nothing else does"),
    ):
        Integration.model_validate({**connector, **changed})


def test_only_a_connector_has_a_time_it_was_verified() -> None:
    connector = make_connector_doc("conn-1", OWNER, make_connector_spec("rest")).model_dump()
    verified = {"connector_verified_at": NOW}

    assert Integration.model_validate({**connector, **verified}).connector_verified_at == NOW
    with pytest.raises(ValidationError, match=value_error_match("only a connector is verified")):
        Integration.model_validate(
            {**connector, **verified, "managed_by": "mcp", "connector_config": None}
        )
