"""Phone-event trigger handler.

Handles the account-level triggers fired by events a paired Android phone sends
over the device tunnel. Nothing registers upstream and no workflow listens: a
tracked todo's subscription is found by user and trigger name.
"""

from typing import ClassVar

from app.constants.log_tags import LogTag
from app.models.workflow_models import TriggerConfig, Workflow
from app.services.triggers.base import TriggerHandler
from app.services.triggers.scope_catalog import TRIGGER_CONFIG_CLASSES
from shared.py.device.capabilities import ANDROID_EVENT_TYPES
from shared.py.wide_events import log


class DeviceTriggerHandler(TriggerHandler):
    """Handler for the phone-event triggers, one per event type in the capability catalog."""

    SUPPORTED_TRIGGERS: ClassVar[list[str]] = list(ANDROID_EVENT_TYPES)

    @property
    def trigger_names(self) -> list[str]:
        return self.SUPPORTED_TRIGGERS

    @property
    def event_types(self) -> set[str]:
        # No Composio webhook carries a phone event: ingest dispatches straight to the todos.
        return set()

    @property
    def registers_instances(self) -> bool:
        return False

    async def register(
        self,
        _user_id: str,
        owner_id: str,
        trigger_name: str,
        trigger_config: TriggerConfig,
    ) -> list[str]:
        """Check the config names this trigger; the phone is told what to emit by its grants."""
        trigger_data = trigger_config.trigger_data
        expected = TRIGGER_CONFIG_CLASSES[trigger_name]

        if trigger_data is not None and not isinstance(trigger_data, expected):
            raise TypeError(
                f"Expected {expected.__name__} for trigger '{trigger_name}', "
                f"but got {type(trigger_data).__name__}"
            )

        log.info(f"{LogTag.TRIGGER} Device trigger enabled", owner_id=owner_id)
        return []

    async def find_workflows(
        self,
        event_type: str,  # noqa: ARG002 -- abstract interface; workflows cannot be built on a phone event
        trigger_id: str,  # noqa: ARG002 -- abstract interface; workflows cannot be built on a phone event
        data: dict[str, object],  # noqa: ARG002 -- abstract interface; workflows cannot be built on a phone event
    ) -> list[Workflow]:
        """Return no workflows: phone events reach tracked todos only."""
        return []


device_trigger_handler = DeviceTriggerHandler()
