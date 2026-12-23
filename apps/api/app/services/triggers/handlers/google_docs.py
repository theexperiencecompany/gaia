"""Google Docs trigger handler."""

from typing import Any, ClassVar, override

from app.models.trigger_configs import (
    GoogleDocsDocumentDeletedConfig,
    GoogleDocsDocumentUpdatedConfig,
    GoogleDocsNewDocumentConfig,
)
from app.models.workflow_models import TriggerConfig
from app.services.triggers.base import TriggerHandler
from app.utils.exceptions import TriggerRegistrationError


class GoogleDocsTriggerHandler(TriggerHandler):
    """Handler for Google Docs triggers."""

    SUPPORTED_TRIGGERS: ClassVar[list[str]] = [
        "google_docs_new_document",
        "google_docs_document_deleted",
        "google_docs_document_updated",
    ]

    SUPPORTED_EVENTS: ClassVar[set[str]] = {
        "GOOGLEDOCS_PAGE_ADDED_TRIGGER",
        "GOOGLEDOCS_DOCUMENT_DELETED_TRIGGER",
        "GOOGLEDOCS_DOCUMENT_UPDATED_TRIGGER",
    }

    TRIGGER_TO_COMPOSIO: ClassVar[dict[str, str]] = {
        "google_docs_new_document": "GOOGLEDOCS_PAGE_ADDED_TRIGGER",
        "google_docs_document_deleted": "GOOGLEDOCS_DOCUMENT_DELETED_TRIGGER",
        "google_docs_document_updated": "GOOGLEDOCS_DOCUMENT_UPDATED_TRIGGER",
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
        """Register Google Docs triggers.

        Raises:
            TriggerRegistrationError: If trigger registration fails
        """
        composio_slug = self.TRIGGER_TO_COMPOSIO.get(trigger_name)
        if not composio_slug:
            raise TriggerRegistrationError(
                f"Unknown Google Docs trigger: {trigger_name}",
                trigger_name,
            )

        trigger_data = trigger_config.trigger_data

        # Validate trigger_data type if provided
        valid_types = (
            GoogleDocsNewDocumentConfig,
            GoogleDocsDocumentDeletedConfig,
            GoogleDocsDocumentUpdatedConfig,
        )
        if not isinstance(trigger_data, valid_types):
            raise TypeError(
                f"Expected one of {[t.__name__ for t in valid_types]} for trigger '{trigger_name}', "
                f"but got {type(trigger_data).__name__}"
            )

        composio_trigger_config: dict[str, Any] = {}

        # Use the base class helper for consistent error handling
        return await self._register_triggers_parallel(
            user_id=user_id,
            trigger_name=trigger_name,
            configs=[composio_trigger_config],
            composio_slug=composio_slug,
        )


google_docs_trigger_handler = GoogleDocsTriggerHandler()
