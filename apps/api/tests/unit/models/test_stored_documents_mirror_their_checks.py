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
from app.models.short_link_models import DeletedTarget, ShortLinkTargetType
from app.models.task_models import TaskEventDocument
from app.models.todo_card_models import SubTask
from app.models.workflow_models import WorkflowStep
from tests.helpers import value_error_match

NOW = datetime(2026, 1, 1, tzinfo=UTC)
OWNER = "6b186d3621a7b3e563cbd586"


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


def test_a_subtask_made_without_an_id_is_given_one() -> None:
    assert SubTask(title="x").id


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
    ("fields", "rule"),
    [
        ({"payload": {}}, "an answer has its own time"),
        ({"trigger_id": "tr"}, "an event keeps its payload until handled"),
        (
            {"trigger_id": "tr", "payload": {}, "handled_at": NOW},
            "an event keeps its payload until handled",
        ),
    ],
    ids=["an-answer-without-its-time", "waiting-without-its-payload", "handled-and-still-kept"],
)
def test_a_task_event_keeps_what_its_run_needs(fields: dict[str, Any], rule: str) -> None:
    event = {"id": "e", "user_id": OWNER, "task_id": "t", "event_key": "k"}

    with pytest.raises(ValidationError, match=value_error_match(rule)):
        TaskEventDocument.model_validate({**event, **fields})
    assert TaskEventDocument.model_validate({**event, "payload": {}, "ready_at": NOW}).id == "e"
