"""Repro: an integration workflow's trigger edit whose database write fails leaves it with no live trigger.

Rule workflows.update_trigger_saga: the new triggers are registered first and the old ones restored if the
change fails. Real WorkflowService.update_workflow; stubbed at their seams: the row read, the Composio
register/unregister calls (recorded) and the row write (raises, as a database error would).
Run: copy into apps/api/tests/e2e/ and run under test-services.sh exec.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.trigger_configs import CalendarEventCreatedConfig
from app.models.workflow_models import TriggerConfig, TriggerType, UpdateWorkflowRequest
from app.services.workflow.service import WorkflowService

pytestmark = pytest.mark.e2e
_MOD = "app.services.workflow.service"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
WORKFLOW_ID = "wf-probe-saga"


def _config(calendar: str, trigger_ids: list[str] | None = None) -> TriggerConfig:
    return TriggerConfig(
        type=TriggerType.INTEGRATION,
        trigger_name="calendar_event_created",
        trigger_data=CalendarEventCreatedConfig(
            trigger_name="calendar_event_created", calendar_ids=[calendar]
        ),
        composio_trigger_ids=trigger_ids,
    )


async def test_failed_row_write_leaves_neither_old_nor_new_trigger_registered() -> None:
    current = MagicMock(
        trigger_config=_config("primary", ["old-trigger"]),
        activated=True,
        gate=None,
        is_public=False,
    )
    live: set[str] = {"old-trigger"}
    calls: list[str] = []

    async def register(**_: object) -> list[str]:
        live.add("new-trigger")
        calls.append("register new")
        return ["new-trigger"]

    async def unregister(_user: str, _name: str, trigger_ids: list[str], _workflow: str) -> None:
        live.difference_update(trigger_ids)
        calls.append(f"unregister {trigger_ids}")

    with (
        patch.object(WorkflowService, "get_workflow", AsyncMock(return_value=current)),
        patch.object(WorkflowService, "_register_integration_triggers", side_effect=register),
        patch(f"{_MOD}.TriggerService.unregister_triggers", side_effect=unregister),
        patch(f"{_MOD}.refuse_a_missing_brief", AsyncMock()),
        patch(
            f"{_MOD}.workflow_repository.update_for_user",
            AsyncMock(side_effect=ConnectionError("database write failed")),
        ),
    ):
        with pytest.raises(ConnectionError):
            await WorkflowService.update_workflow(
                WORKFLOW_ID, UpdateWorkflowRequest(trigger_config=_config("work")), USER_ID
            )
    print(f"\ncalls: {calls}\nlive Composio triggers after the failed edit: {sorted(live)}")
    print("row still lists composio_trigger_ids: ['old-trigger'] (the write failed)")
    assert live == {"old-trigger"}, (
        "the old trigger was not restored: the workflow listens to nothing"
    )
