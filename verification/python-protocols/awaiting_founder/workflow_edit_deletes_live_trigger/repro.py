"""Editing an integration workflow without changing its trigger deletes the live Composio trigger.

Run from the repo root:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/workflow_edit_deletes_live_trigger/repro.py
Real: WorkflowService.update_workflow, TriggerService.register/unregister (reference count included),
the calendar handler's register and the base handler's unregister. Stubbed at seams: Composio's
client (an upsert: one instance per (account, slug, config), as test_reregister_calendar_starting_soon
documents), the repositories (in memory), and the integration-connected check.
"""

import asyncio
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.constants.workflows import WorkflowDelivery
from app.models.trigger_configs import CalendarEventStartingSoonConfig
from app.models.workflow_models import (
    TriggerConfig,
    TriggerType,
    UpdateWorkflowRequest,
    Workflow,
    WorkflowDocument,
    WorkflowStep,
)
from app.services.workflow.service import WorkflowService

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
WORKFLOW_ID = "wf_repro"
LIVE: set[str] = set()


class FakeTriggers:
    def create(
        self, *, connected_account_id: str, slug: str, trigger_config: dict
    ) -> SimpleNamespace:
        key = json.dumps([connected_account_id, slug, trigger_config], sort_keys=True)
        trigger_id = "ti_" + hashlib.sha256(key.encode()).hexdigest()[:8]
        LIVE.add(trigger_id)  # an identical config lands on the same instance
        return SimpleNamespace(trigger_id=trigger_id)

    def delete(self, *, trigger_id: str) -> None:
        LIVE.discard(trigger_id)


def trigger(ids: list[str] | None) -> TriggerConfig:
    return TriggerConfig(
        type=TriggerType.INTEGRATION,
        trigger_name="calendar_event_starting_soon",
        trigger_data=CalendarEventStartingSoonConfig(
            trigger_name="calendar_event_starting_soon",
            calendar_ids=["primary"],
            minutes_before_start=10,
        ),
        composio_trigger_ids=ids,
    )


def workflow(config: TriggerConfig, title: str) -> Workflow:
    return Workflow(
        delivery=WorkflowDelivery.NOW,
        id=WORKFLOW_ID,
        user_id=USER_ID,
        title=title,
        description="d",
        prompt="p",
        activated=True,
        steps=[WorkflowStep(id="s0", title="s", description="d")],
        trigger_config=config,
        is_todo_workflow=False,
    )


async def edit(*, changed_config: bool, write_fails: bool) -> None:
    LIVE.clear()
    first = trigger(None)
    composio = SimpleNamespace(composio=SimpleNamespace(triggers=FakeTriggers()))
    base = "app.services.triggers.base"
    with (
        patch(f"{base}.get_composio_service", return_value=composio),
        patch(f"{base}.primary_account_for_trigger", AsyncMock(return_value="ca_1")),
        patch(
            "app.services.oauth.oauth_service.check_integration_status",
            AsyncMock(return_value=True),
        ),
        patch(
            "app.services.workflow.trigger_service.workflow_repository.count_trigger_references",
            AsyncMock(return_value=0),
        ),
        patch(
            "app.services.workflow.trigger_service.todo_repository.count_trigger_references",
            AsyncMock(return_value=0),
        ),
    ):
        ids = await WorkflowService._register_integration_triggers(WORKFLOW_ID, USER_ID, first)
        stored = workflow(trigger(ids), "Before")
        print(f"  created: stored trigger ids {ids}; live on Composio {sorted(LIVE)}")

        # The web modal sends the whole trigger_config on every save, even when only the title changed.
        new_config = trigger(ids)
        if changed_config:
            new_config.trigger_data.minutes_before_start = 30
        request = UpdateWorkflowRequest(title="After", trigger_config=new_config)
        edited = workflow(new_config, "After")
        write = (
            AsyncMock(side_effect=RuntimeError("db blip"))
            if write_fails
            else AsyncMock(return_value=WorkflowDocument(**edited.model_dump()))
        )
        with (
            patch.object(WorkflowService, "get_workflow", AsyncMock(side_effect=[stored, edited])),
            patch("app.services.workflow.service.workflow_repository.update_for_user", write),
            patch("app.services.workflow.service.refuse_a_missing_brief", AsyncMock()),
            patch("app.services.workflow.service.release_on_tell_me_now", AsyncMock()),
            patch("app.services.workflow.service.report_wait_met", AsyncMock()),
        ):
            try:
                await WorkflowService.update_workflow(WORKFLOW_ID, request, USER_ID)
            except RuntimeError:
                print("  the save raised (db blip)")
    row = ids if (write_fails or not changed_config) else sorted(LIVE)
    print(f"  after the edit: row names {row}; live on Composio {sorted(LIVE)}")
    print(
        "  REPRODUCED: the row's trigger is not live on Composio"
        if not set(row) <= LIVE
        else "  ok: the row's trigger is live"
    )


async def main() -> None:
    print("1. title-only edit (trigger_config sent unchanged), write succeeds")
    await edit(changed_config=False, write_fails=False)
    print("2. edit that changes the trigger (minutes_before_start 10 -> 30), write fails")
    await edit(changed_config=True, write_fails=True)


asyncio.run(main())
