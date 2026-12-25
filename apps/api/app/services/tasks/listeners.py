"""Asking an app to send its events for a trigger, and telling it to stop once nothing needs them.

The app is asked before the trigger is stored, so one that could never fire is refused there and
then. Letting go is owed through the outbox: it happens even if the app is down when a task ends.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from app.config.oauth_config import all_integrations
from app.constants.tasks import TriggerKind, TriggerStatus
from app.constants.triggers import GAIA_EVENT_TRIGGERS
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import Owed, TaskListenerSync
from app.models.task_models import TaskTriggerDocument
from app.models.trigger_configs import SANDBOX_RUN_TRIGGER
from app.models.trigger_subscription_models import SubscriptionCondition, SubscriptionResolution
from app.schemas.tasks import EventTriggerInput, TriggerInput, WatchTriggerInput
from app.services.tasks.errors import rule_broken
from app.services.tasks.watching.beginning import Watching, begin_watching
from app.services.triggers import get_handler_by_name
from app.services.triggers.subscription_validation import validate_conditions
from app.services.workflow.integration_requirements import confirm_disconnected
from app.services.workflow.trigger_service import TriggerService, build_trigger_config
from app.utils.exceptions import TriggerRegistrationError
from shared.py.ids import new_object_id
from shared.py.wide_events import log


@dataclass(frozen=True)
class Listening:
    """What an app agreed to send for one event trigger."""

    integration_id: str | None
    resolution: SubscriptionResolution
    conditions: list[SubscriptionCondition] = field(default_factory=list)
    provider_trigger_ids: list[str] = field(default_factory=list)


#: What stands behind a trigger before it is stored: an app's agreement, or a source read once.
Agreed = Listening | Watching


async def listen_for(
    user_id: str, task_id: str, triggers: Sequence[TriggerInput]
) -> dict[int, Agreed]:
    """Ask the apps behind the event triggers to send their events; return what each agreed to, by position.

    All or none: when one is refused, what the others agreed to is let go again.
    """
    agreed: dict[int, Agreed] = {}
    try:
        for position, trigger in enumerate(triggers):
            if isinstance(trigger, EventTriggerInput):
                agreed[position] = await _ask(user_id, task_id, trigger)
            elif isinstance(trigger, WatchTriggerInput):
                agreed[position] = await begin_watching(user_id, trigger, datetime.now(UTC))
    except Exception:
        await forget(user_id, triggers, agreed)
        raise
    return agreed


async def forget(user_id: str, triggers: Sequence[TriggerInput], agreed: dict[int, Agreed]) -> None:
    """Let go of what apps agreed to send for triggers that were never stored."""
    for position, listening in agreed.items():
        trigger = triggers[position]
        if (
            isinstance(trigger, EventTriggerInput)
            and isinstance(listening, Listening)
            and listening.provider_trigger_ids
        ):
            await TriggerService.unregister_triggers(
                user_id, trigger.trigger_name, listening.provider_trigger_ids
            )


async def _ask(user_id: str, task_id: str, trigger: EventTriggerInput) -> Listening:
    if trigger.trigger_name == SANDBOX_RUN_TRIGGER:
        return Listening(None, SubscriptionResolution.ACCOUNT)
    checked = validate_conditions(trigger.trigger_name, trigger.conditions)
    if not checked.ok:
        raise rule_broken(" ".join(checked.errors))
    if trigger.trigger_name in GAIA_EVENT_TRIGGERS:
        return Listening(None, SubscriptionResolution.ACCOUNT, checked.conditions)
    handler = get_handler_by_name(trigger.trigger_name)
    integration_id = app_of(trigger.trigger_name)
    if handler is None or integration_id is None:
        raise rule_broken(f"GAIA can't listen for {trigger.trigger_name}")
    try:
        config = build_trigger_config(trigger.trigger_name, trigger.config)
    except ValidationError as invalid:
        wrong: ErrorDetails = invalid.errors()[0]
        raise rule_broken(f"Check the event's settings: {wrong['msg']}") from invalid
    resolution = (
        SubscriptionResolution.TRIGGER_ID
        if handler.registers_instances
        else SubscriptionResolution.ACCOUNT
    )
    if handler.registers_instances and await confirm_disconnected(user_id, [integration_id]):
        # Nobody to ask yet: app_connected asks once there is.
        return Listening(integration_id, resolution, checked.conditions)
    try:
        ids = await TriggerService.register_triggers(user_id, task_id, trigger.trigger_name, config)
    except TriggerRegistrationError as refused:
        raise rule_broken("The app didn't accept this event. Check its settings") from refused
    if handler.registers_instances and not ids:
        raise rule_broken("The app accepted this event but would never send it")
    return Listening(integration_id, resolution, checked.conditions, ids)


def app_of(trigger_name: str) -> str | None:
    """Return the integration an event comes from."""
    return next(
        (
            integration.id
            for integration in all_integrations()
            for trigger in integration.associated_triggers
            if trigger.trigger_schema is not None and trigger.trigger_schema.slug == trigger_name
        ),
        None,
    )


@unit_of_work
async def let_go(triggers: Sequence[TaskTriggerDocument]) -> None:
    """Owe the apps behind these triggers the news that nothing needs their events any more."""
    for trigger in triggers:
        if trigger.provider_trigger_ids:
            await task_trigger_repository.set_provider_ids(trigger.id, trigger.user_id, [])
            await _owe(trigger, released=trigger.provider_trigger_ids)


async def listen_again(triggers: Sequence[TaskTriggerDocument]) -> None:
    """Owe the apps behind these triggers a new request for their events."""
    for trigger in triggers:
        if (
            trigger.kind is TriggerKind.EVENT
            and trigger.resolution is SubscriptionResolution.TRIGGER_ID
            and not trigger.provider_trigger_ids
            and trigger.status is not TriggerStatus.ENDED
        ):
            await _owe(trigger, is_wanted=True)


async def listen_through(triggers: Sequence[TaskTriggerDocument]) -> None:
    """Owe the apps behind these triggers a request made as the account that is primary now."""
    for trigger in triggers:
        # One with no ids listens to nothing: its task is over, or a request for it is owed already.
        if trigger.provider_trigger_ids and trigger.status is not TriggerStatus.ENDED:
            await _owe(trigger, is_wanted=True)


async def _owe(
    trigger: TaskTriggerDocument, *, released: Sequence[str] = (), is_wanted: bool = False
) -> None:
    if trigger.trigger_name is None:
        # Only an app's event has an app behind it.
        return
    await outbox_repository.add(
        [
            Owed(
                payload=TaskListenerSync(
                    user_id=trigger.user_id,
                    trigger_id=trigger.id,
                    trigger_name=trigger.trigger_name,
                    released=list(released),
                    is_wanted=is_wanted,
                ),
                key=f"{trigger.id}:{new_object_id()}",
            )
        ],
        user_id=trigger.user_id,
    )


async def sync_listener(owed: TaskListenerSync) -> None:
    """Carry out what a trigger owes its app; raises to be tried again."""
    if owed.released and not await TriggerService.unregister_triggers(
        owed.user_id, owed.trigger_name, owed.released
    ):
        raise TriggerRegistrationError("the app did not let go of a trigger", owed.trigger_name)
    if not owed.is_wanted:
        return
    trigger = await task_trigger_repository.get(owed.trigger_id, user_id=owed.user_id)
    if trigger is None:
        return
    ids = await TriggerService.register_triggers(
        owed.user_id,
        trigger.task_id,
        owed.trigger_name,
        build_trigger_config(owed.trigger_name, trigger.config),
    )
    if not await task_trigger_repository.set_provider_ids(trigger.id, owed.user_id, ids):
        log.warning("tasks.listener_gone_while_asking", trigger_id=trigger.id)
        await TriggerService.unregister_triggers(owed.user_id, owed.trigger_name, ids)
        return
    # What it heard through before is let go only now, so nothing is missed in between.
    if stale := [old for old in trigger.provider_trigger_ids if old not in ids]:
        await TriggerService.unregister_triggers(owed.user_id, owed.trigger_name, stale)
