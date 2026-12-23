"""
Gmail poll trigger handler.

Handles interval-based Gmail polling using the gmail_poll_inbox trigger.

Unlike GmailTriggerHandler (which matches tasks by user_id), this handler
registers a real Composio trigger ID and matches tasks by that ID —
consistent with all other integration handlers (calendar, github, etc.).

This handler is used by built-in tasks that should poll Gmail on a schedule
rather than fire on every single incoming email.
"""

from typing import ClassVar, override

from app.models.trigger_configs import GmailPollInboxConfig
from app.models.workflow_models import TriggerConfig
from app.services.triggers.base import TriggerHandler
from app.utils.exceptions import TriggerRegistrationError


class GmailPollTriggerHandler(TriggerHandler):
    """Interval-based Gmail polling trigger handler.

    Registers GMAIL_NEW_GMAIL_MESSAGE with a polling interval via Composio.

    Does NOT claim GMAIL_NEW_GMAIL_MESSAGE in event_types — GmailTriggerHandler
    owns that event and calls into this handler's find_workflows() for poll-based
    tasks. This avoids overwriting the event routing in the registry.
    """

    SUPPORTED_TRIGGERS: ClassVar[list[str]] = ["gmail_poll_inbox"]
    SUPPORTED_EVENTS: ClassVar[set[str]] = set()

    TRIGGER_TO_COMPOSIO: ClassVar[dict[str, str]] = {
        "gmail_poll_inbox": "GMAIL_NEW_GMAIL_MESSAGE",
    }

    @property
    @override
    def trigger_names(self) -> list[str]:
        return self.SUPPORTED_TRIGGERS

    @property
    @override
    def event_types(self) -> set[str]:
        return self.SUPPORTED_EVENTS

    @override
    async def register(
        self,
        user_id: str,
        _owner_id: str,
        trigger_name: str,
        trigger_config: TriggerConfig,
    ) -> list[str]:
        """Register a polling Gmail trigger with the configured interval.

        Returns the Composio trigger id so tasks can be matched by
        trigger_id in find_workflows().
        """
        trigger_data = trigger_config.trigger_data

        if not isinstance(trigger_data, GmailPollInboxConfig):
            raise TriggerRegistrationError(
                f"Expected GmailPollInboxConfig for trigger '{trigger_name}', "
                f"but got {type(trigger_data).__name__ if trigger_data else 'None'}",
                trigger_name,
            )

        composio_slug = self.TRIGGER_TO_COMPOSIO.get(trigger_name)
        if not composio_slug:
            raise TriggerRegistrationError(
                f"Unknown gmail poll trigger: {trigger_name}",
                trigger_name,
            )

        composio_config = {"interval": trigger_data.interval}

        return await self._register_triggers_parallel(
            user_id=user_id,
            trigger_name=trigger_name,
            configs=[composio_config],
            composio_slug=composio_slug,
        )


gmail_poll_trigger_handler = GmailPollTriggerHandler()
