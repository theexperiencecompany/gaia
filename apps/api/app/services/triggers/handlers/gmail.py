"""
Gmail trigger handler.

Handles the account-level Gmail triggers: new inbox messages and mail the user sent.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import ClassVar, override

from app.constants.log_tags import LogTag
from app.constants.triggers import (
    GMAIL_EMAIL_SENT_COMPOSIO_SLUG,
    GMAIL_EMAIL_SENT_TRIGGER_NAME,
    GMAIL_NEW_MESSAGE_TRIGGER_NAME,
)
from app.models.trigger_configs import TRIGGER_CONFIG_CLASSES
from app.models.workflow_models import TriggerConfig
from app.services.triggers.base import TriggerHandler
from app.services.triggers.gmail_signals import gmail_message_signals
from shared.py.wide_events import log

# One Composio event per GAIA trigger: both are account-level, so the event type is
# the only thing that keeps a sent-mail watch from waking on inbound mail.
_EVENTS: Mapping[str, str] = MappingProxyType(
    {
        "GMAIL_NEW_GMAIL_MESSAGE": GMAIL_NEW_MESSAGE_TRIGGER_NAME,
        GMAIL_EMAIL_SENT_COMPOSIO_SLUG: GMAIL_EMAIL_SENT_TRIGGER_NAME,
    }
)


class GmailTriggerHandler(TriggerHandler):
    """Handler for Gmail triggers.

    Gmail triggers differ from other integrations in that they match tasks
    by user_id rather than by trigger_id, since Gmail uses account-level triggers
    via Composio (no per-resource registration like calendars).
    """

    SUPPORTED_TRIGGERS: ClassVar[list[str]] = list(_EVENTS.values())

    SUPPORTED_EVENTS: ClassVar[set[str]] = set(_EVENTS)

    @property
    @override
    def trigger_names(self) -> list[str]:
        return self.SUPPORTED_TRIGGERS

    @property
    @override
    def event_types(self) -> set[str]:
        return self.SUPPORTED_EVENTS

    @override
    def trigger_names_for_event(self, event_type: str) -> list[str]:
        return [_EVENTS[event_type]]

    @override
    def event_signals(self, event_type: str, data: Mapping[str, object]) -> Mapping[str, object]:
        if _EVENTS[event_type] != GMAIL_NEW_MESSAGE_TRIGGER_NAME:
            return {}
        return gmail_message_signals(data)

    @property
    @override
    def registers_instances(self) -> bool:
        # Composio fires both Gmail triggers on the connected account (armed once
        # at connect), not on a per-owner instance — register() has no ids to return.
        return False

    @override
    async def register(
        self,
        _user_id: str,
        owner_id: str,
        trigger_name: str,
        trigger_config: TriggerConfig,
    ) -> list[str]:
        """Gmail triggers are automatically handled by Composio connection.

        No explicit registration needed - triggers fire on connected account.
        """
        trigger_data = trigger_config.trigger_data
        expected = TRIGGER_CONFIG_CLASSES[trigger_name]

        if not isinstance(trigger_data, expected):
            raise TypeError(
                f"Expected {expected.__name__} for trigger '{trigger_name}', "
                f"but got {type(trigger_data).__name__}"
            )

        log.info(f"{LogTag.TRIGGER} Gmail trigger enabled", owner_id=owner_id)
        return []  # No explicit trigger IDs for Gmail


gmail_trigger_handler = GmailTriggerHandler()
