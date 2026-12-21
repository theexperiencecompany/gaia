"""A primary change whose trigger re-registration fails is reported as success and never retried.

Run from the repo root:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/integrations_primary_resync_failure/repro.py
Real: _set_primary_account, resync_primary_bound_triggers, TriggerService.resync_user_workflow_triggers
(whose per-workflow failure is returned as ResyncOutcome.failed), pick of the gmail integration.
Stubbed at seams: the account record store (in memory), the workflow lookup (one active gmail
workflow), TriggerService.register_triggers (Composio: 503 on its first call, fine after), the
todo-watch resync and analytics.
"""

import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from app.services.integrations import integration_account_lifecycle as lifecycle
from app.services.workflow.trigger_service import TriggerService

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
INTEGRATION = "gmail"


def _record(primary: str) -> UserIntegrationDocument:
    accounts = [
        IntegrationAccount(id="acc_old", connected_account_id="ca_old", label="old@x.com"),
        IntegrationAccount(id="acc_new", connected_account_id="ca_new", label="new@x.com"),
    ]
    return UserIntegrationDocument(
        user_id=USER_ID, integration_id=INTEGRATION, accounts=accounts, primary_account_id=primary
    )


async def main() -> int:
    store = {"record": _record("acc_old")}

    async def get_record(_user: str, _integration: str) -> UserIntegrationDocument:
        return store["record"]

    async def save(
        _user: str, _integration: str, _accounts: list, primary: str | None
    ) -> UserIntegrationDocument:
        store["record"] = store["record"].model_copy(update={"primary_account_id": primary})
        return store["record"]

    workflow = SimpleNamespace(
        id="wf_new_mail",
        trigger_config=SimpleNamespace(trigger_name="gmail_new_message", composio_trigger_ids=[]),
    )
    register = AsyncMock(side_effect=[RuntimeError("composio 503"), ["trg_new"]])
    with (
        patch.object(lifecycle, "get_account_record", get_record),
        patch.object(lifecycle, "save_accounts", save),
        patch.object(lifecycle, "capture"),
        patch.object(
            lifecycle, "resync_subscriptions_for_trigger_names", AsyncMock(return_value=0)
        ),
        patch(
            "app.services.workflow.trigger_service.workflow_repository.find_active_integration_workflows",
            AsyncMock(return_value=[workflow]),
        ),
        patch.object(TriggerService, "register_triggers", register),
    ):
        await lifecycle._set_primary_account(USER_ID, INTEGRATION, "acc_new")
        print(
            f"1st make-primary returned normally; primary is now {store['record'].primary_account_id}"
        )
        print(f"  register_triggers calls: {register.await_count} (it raised)")
        await lifecycle._set_primary_account(USER_ID, INTEGRATION, "acc_new")
        print(f"2nd make-primary (the retry) -> register_triggers calls: {register.await_count}")
    stuck = register.await_count == 1
    print(
        "REPRODUCED: primary moved, the workflow's trigger was never re-registered, and the retry does nothing"
        if stuck
        else "not reproduced"
    )
    return 0 if stuck else 1


sys.exit(asyncio.run(main()))
