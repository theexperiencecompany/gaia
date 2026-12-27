"""Only the server names Composio trigger ids and switches an integration workflow on."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.workflows import WorkflowDelivery
from app.models.trigger_configs import CalendarEventCreatedConfig
from app.models.workflow_models import (
    CreateWorkflowRequest,
    IntegrationRef,
    PublicWorkflowRow,
    TriggerConfig,
    TriggerType,
    UpdateWorkflowRequest,
    Workflow,
    WorkflowCreatorInfo,
    WorkflowDocument,
    WorkflowOrigin,
    WorkflowStep,
    WorkflowUpdate,
)
from app.services.workflow.service import WorkflowService

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
WORKFLOW_ID = "wf_authority"
_SERVICE = "app.services.workflow.service"
_REPO = f"{_SERVICE}.workflow_repository"


def _integration_trigger(
    ids: list[str] | None = None,
    next_run: datetime | None = None,
) -> TriggerConfig:
    return TriggerConfig(
        type=TriggerType.INTEGRATION,
        trigger_name="calendar_event_created",
        trigger_data=CalendarEventCreatedConfig(
            trigger_name="calendar_event_created", calendar_ids=["primary"]
        ),
        composio_trigger_ids=ids,
        next_run=next_run,
    )


def _workflow(trigger: TriggerConfig, *, activated: bool) -> Workflow:
    return Workflow(
        delivery=WorkflowDelivery.NOW,
        id=WORKFLOW_ID,
        user_id=USER_ID,
        title="Watch my calendar",
        description="d",
        prompt="p",
        activated=activated,
        steps=[WorkflowStep(id="s1", title="S", description="D")],
        trigger_config=trigger,
        is_todo_workflow=False,
    )


def _create_request(trigger: TriggerConfig) -> CreateWorkflowRequest:
    return CreateWorkflowRequest(
        title="Watch my calendar",
        prompt="p",
        delivery=WorkflowDelivery.NOW,
        trigger_config=trigger,
        steps=[WorkflowStep(id="s1", title="S", description="D")],
    )


def test_create_request_drops_client_supplied_trigger_ids_and_next_run() -> None:
    request = _create_request(_integration_trigger(["ti_victim"], datetime.now(UTC)))

    assert request.trigger_config.composio_trigger_ids is None
    assert request.trigger_config.next_run is None


def test_update_request_drops_client_supplied_trigger_ids_and_next_run() -> None:
    request = UpdateWorkflowRequest(
        trigger_config=_integration_trigger(["ti_victim"], datetime.now(UTC))
    )

    assert request.trigger_config is not None
    assert request.trigger_config.composio_trigger_ids is None
    assert request.trigger_config.next_run is None


async def test_create_does_not_store_client_named_trigger_ids() -> None:
    request = _create_request(_integration_trigger(["ti_victim"]))
    with (
        patch(f"{_SERVICE}.require_owner", AsyncMock(return_value=MagicMock())),
        patch(f"{_SERVICE}.refuse_a_missing_brief", AsyncMock()),
        patch(
            f"{_SERVICE}.compute_missing_integrations",
            AsyncMock(return_value=[IntegrationRef(id="googlecalendar", name="Google Calendar")]),
        ),
        patch(f"{_SERVICE}.workflow_scheduler"),
        patch(f"{_REPO}.create", new=AsyncMock(side_effect=lambda doc: doc)),
    ):
        stored = await WorkflowService.create_workflow(
            request, USER_ID, created_via=WorkflowOrigin.USER_CREATED
        )

    assert not stored.trigger_config.composio_trigger_ids
    assert stored.activated is False


async def test_updating_trigger_config_on_inactive_workflow_ignores_client_ids() -> None:
    current = _workflow(_integration_trigger(None), activated=False)
    updated = _workflow(_integration_trigger(None), activated=False)
    captured: dict[str, Any] = {}

    async def _write(_workflow_id: str, _user_id: str, update: WorkflowUpdate) -> WorkflowDocument:
        captured["update"] = update
        return WorkflowDocument(**updated.model_dump())

    request = UpdateWorkflowRequest(trigger_config=_integration_trigger(["ti_victim"]))
    with (
        patch(
            f"{_SERVICE}.WorkflowService.get_workflow",
            AsyncMock(side_effect=[current, updated]),
        ),
        patch(f"{_SERVICE}.refuse_a_missing_brief", AsyncMock()),
        patch(f"{_REPO}.update_for_user", new=AsyncMock(side_effect=_write)),
        patch(f"{_SERVICE}.release_on_tell_me_now", AsyncMock()),
        patch(f"{_SERVICE}.report_wait_met", AsyncMock()),
    ):
        await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)

    update = captured["update"]
    assert isinstance(update, WorkflowUpdate)
    trigger_config = update.trigger_config
    assert trigger_config is not None
    assert trigger_config.composio_trigger_ids != ["ti_victim"]


async def test_put_activation_registers_and_stores_server_trigger_ids() -> None:
    current = _workflow(_integration_trigger(None), activated=False)
    updated = _workflow(_integration_trigger(["ti_server"]), activated=True)
    captured: dict[str, Any] = {}

    async def _write(_workflow_id: str, _user_id: str, update: WorkflowUpdate) -> WorkflowDocument:
        captured["update"] = update
        return WorkflowDocument(**updated.model_dump())

    register = AsyncMock(return_value=["ti_server"])
    with (
        patch(
            f"{_SERVICE}.WorkflowService.get_workflow",
            AsyncMock(side_effect=[current, updated]),
        ),
        patch(f"{_SERVICE}.refuse_a_missing_brief", AsyncMock()),
        patch(f"{_SERVICE}.compute_missing_integrations", AsyncMock(return_value=[])),
        patch(
            f"{_SERVICE}.WorkflowService._register_integration_triggers",
            new=register,
        ),
        patch(f"{_REPO}.update_for_user", new=AsyncMock(side_effect=_write)),
        patch(f"{_SERVICE}.release_on_tell_me_now", AsyncMock()),
        patch(f"{_SERVICE}.report_wait_met", AsyncMock()),
    ):
        await WorkflowService.update_workflow(
            WORKFLOW_ID, UpdateWorkflowRequest(activated=True), USER_ID
        )

    register.assert_awaited_once()
    update = captured["update"]
    assert isinstance(update, WorkflowUpdate)
    assert update.activated is True
    trigger_config = update.trigger_config
    assert trigger_config is not None
    assert trigger_config.composio_trigger_ids == ["ti_server"]


async def test_public_card_hides_trigger_ids_and_next_run() -> None:
    trigger = _integration_trigger(["ti_secret"], datetime(2027, 1, 1, tzinfo=UTC))
    workflow = _workflow(trigger, activated=True)
    fields: dict[str, Any] = {**workflow.model_dump(), "slug": "public-watch"}
    row = PublicWorkflowRow(**fields, creator_info=WorkflowCreatorInfo(name="Creator"))

    card = await WorkflowService._format_public_workflow(row)

    assert card.trigger_config is not None
    assert card.trigger_config.trigger_name == "calendar_event_created"
    assert card.trigger_config.composio_trigger_ids is None
    assert card.trigger_config.next_run is None
