"""Replay the primary-change model on the real _set_primary_account and trigger resync.

Real: _set_primary_account, resync_primary_bound_triggers, TriggerService.resync_user_workflow_triggers.
Stubbed at seams: the account record store, the workflow lookup (one active gmail workflow),
register_triggers (parks at "register"; the model's step says whether Composio answers), todo-watch
resync, analytics.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.traces import Behaviour, Step

from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from app.services.integrations import integration_account_lifecycle as lifecycle
from app.services.workflow.trigger_service import TriggerService

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
INTEGRATION = "gmail"


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    accounts = [
        IntegrationAccount(id="acc_old", connected_account_id="ca_old", label="old@x.com"),
        IntegrationAccount(id="acc_new", connected_account_id="ca_new", label="new@x.com"),
    ]
    store = {
        "record": UserIntegrationDocument(
            user_id=USER_ID,
            integration_id=INTEGRATION,
            accounts=accounts,
            primary_account_id="acc_old",
        ),
        "registered_on": "old",
        "works": True,
        "calls": 0,
    }

    async def get_record(*_: object) -> UserIntegrationDocument:
        return store["record"]

    async def save(_u: str, _i: str, _a: list, primary: str | None) -> UserIntegrationDocument:
        store["record"] = store["record"].model_copy(update={"primary_account_id": primary})
        return store["record"]

    async def register(*_: object, **__: object) -> list[str]:
        await scheduler.gate("register")
        if not store["works"]:
            raise RuntimeError("composio 503")
        store["registered_on"] = "new"
        return ["trg_new"]

    workflow = SimpleNamespace(
        id="wf",
        trigger_config=SimpleNamespace(trigger_name="gmail_new_message", composio_trigger_ids=[]),
    )

    async def take(step: Step) -> None:
        if step.action == "make_primary":
            await scheduler.spawn(
                "u1", lifecycle._set_primary_account(USER_ID, INTEGRATION, "acc_new")
            )
        elif step.action == "register":
            store["works"] = bool(step.arguments[0])
            await scheduler.step("u1", "register")
        else:
            store["calls_before_retry"] = store["calls"]
            await scheduler.spawn(
                "u2", lifecycle._set_primary_account(USER_ID, INTEGRATION, "acc_new")
            )

    async def check(model: dict[str, object]) -> None:
        primary = "new" if store["record"].primary_account_id == "acc_new" else "old"
        _expect("primary", model["primary"], primary)
        _expect("registered_on", model["registered_on"], store["registered_on"])
        if model["phase"] == "done":
            outcome = scheduler.outcome("u1")
            if isinstance(outcome, BaseException):
                raise ConformanceError(
                    f"make-primary raised {outcome!r}, the model says the user is not told"
                )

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
        patch(
            "app.services.workflow.trigger_service.workflow_repository.set_composio_trigger_ids",
            AsyncMock(),
        ),
        patch.object(TriggerService, "register_triggers", register),
    ):
        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
