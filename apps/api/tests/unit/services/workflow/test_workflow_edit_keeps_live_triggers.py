"""Saving a workflow never leaves its row naming a trigger Composio no longer has."""

from collections.abc import Iterator, Mapping
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.workflows import WorkflowDelivery
from app.models.trigger_configs import CalendarEventStartingSoonConfig
from app.models.workflow_models import (
    TriggerConfig,
    TriggerType,
    UpdateWorkflowRequest,
    Workflow,
    WorkflowDocument,
    WorkflowStep,
    WorkflowUpdate,
)
from app.services.workflow.service import WorkflowService

pytestmark = pytest.mark.unit

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
WORKFLOW_ID = "wf_edit"
_SERVICE = "app.services.workflow.service"
_TRIGGERS = "app.services.workflow.trigger_service"
_BASE = "app.services.triggers.base"


class _Composio:
    """Composio's trigger store: an identical config registers as the same trigger."""

    def __init__(self) -> None:
        self.live: set[str] = set()

    def create(
        self, *, connected_account_id: str, slug: str, trigger_config: Mapping[str, object]
    ) -> SimpleNamespace:
        trigger_id = json.dumps([connected_account_id, slug, trigger_config], sort_keys=True)
        self.live.add(trigger_id)
        return SimpleNamespace(trigger_id=trigger_id)

    def delete(self, *, trigger_id: str) -> None:
        self.live.remove(trigger_id)


def _trigger(minutes: int, ids: list[str] | None = None) -> TriggerConfig:
    return TriggerConfig(
        type=TriggerType.INTEGRATION,
        trigger_name="calendar_event_starting_soon",
        trigger_data=CalendarEventStartingSoonConfig(
            trigger_name="calendar_event_starting_soon",
            calendar_ids=["primary"],
            minutes_before_start=minutes,
        ),
        composio_trigger_ids=ids,
    )


def _workflow(trigger: TriggerConfig) -> Workflow:
    return Workflow(
        delivery=WorkflowDelivery.NOW,
        id=WORKFLOW_ID,
        user_id=USER_ID,
        title="Before",
        description="d",
        prompt="p",
        activated=True,
        steps=[WorkflowStep(id="s0", title="s", description="d")],
        trigger_config=trigger,
        is_todo_workflow=False,
    )


@pytest.fixture
def composio() -> Iterator[_Composio]:
    store = _Composio()
    with (
        patch(
            f"{_BASE}.get_composio_service",
            return_value=SimpleNamespace(composio=SimpleNamespace(triggers=store)),
        ),
        patch(f"{_BASE}.primary_account_for_trigger", AsyncMock(return_value="ca_1")),
        patch(
            "app.services.oauth.oauth_service.check_integration_status",
            AsyncMock(return_value=True),
        ),
        patch(
            f"{_TRIGGERS}.workflow_repository.count_trigger_references", AsyncMock(return_value=0)
        ),
        patch(f"{_TRIGGERS}.todo_repository.count_trigger_references", AsyncMock(return_value=0)),
        patch(f"{_SERVICE}.release_on_tell_me_now", AsyncMock()),
        patch(f"{_SERVICE}.report_wait_met", AsyncMock()),
        patch(f"{_SERVICE}.refuse_a_missing_brief", AsyncMock()),
    ):
        yield store


async def _save(minutes: int, *, write_fails: bool = False) -> list[str]:
    """Create a 10-minute workflow, save it with minutes, and return the ids its row then names."""
    ids = await WorkflowService._register_integration_triggers(WORKFLOW_ID, USER_ID, _trigger(10))
    row = _workflow(_trigger(10, ids))

    async def write(_id: str, _user: str, update: WorkflowUpdate) -> WorkflowDocument:
        if write_fails:
            raise RuntimeError("db blip")
        assert update.trigger_config is not None
        row.trigger_config = update.trigger_config
        return WorkflowDocument(**row.model_dump())

    with (
        patch.object(WorkflowService, "get_workflow", AsyncMock(side_effect=lambda *_: row)),
        patch(f"{_SERVICE}.workflow_repository.update_for_user", write),
    ):
        # The editor sends the whole trigger on every save, changed or not.
        request = UpdateWorkflowRequest(title="After", trigger_config=_trigger(minutes, ids))
        if write_fails:
            with pytest.raises(RuntimeError, match="db blip"):
                await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)
        else:
            await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)
    return row.trigger_config.composio_trigger_ids or []


@pytest.mark.parametrize(
    ("minutes", "write_fails"),
    [
        pytest.param(10, False, marks=pytest.mark.regression, id="same trigger"),
        pytest.param(10, True, marks=pytest.mark.regression, id="same trigger, save fails"),
        pytest.param(30, False, id="changed trigger"),
        pytest.param(30, True, marks=pytest.mark.regression, id="changed trigger, save fails"),
    ],
)
async def test_the_triggers_a_saved_row_names_are_the_ones_live(
    composio: _Composio, minutes: int, write_fails: bool
) -> None:
    stored = await _save(minutes, write_fails=write_fails)

    assert stored
    assert set(stored) == composio.live
