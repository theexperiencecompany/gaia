"""
Notion trigger payload and tool output models.

Field sets verified against the Composio triggers_types API (2026-08);
the legacy NOTION_PAGE_ADDED_TO_DATABASE / NOTION_PAGE_UPDATED_TRIGGER /
NOTION_ALL_PAGE_EVENTS_TRIGGER slugs are retired upstream.
"""

from typing import Any

from pydantic import BaseModel, Field

EVENT_ID_DESCRIPTION = "Unique ID of the webhook event"
EVENT_TYPE_DESCRIPTION = "Notion webhook event type"
TIMESTAMP_DESCRIPTION = "ISO 8601 event timestamp"
WORKSPACE_ID_DESCRIPTION = "Workspace where the event occurred"
WORKSPACE_NAME_DESCRIPTION = "Workspace name from the event"


NOTION_AUTHORS_DESCRIPTION = "Actors who performed the action"


class NotionPageCreatedPayload(BaseModel):
    """Payload for NOTION_PAGE_CREATED."""

    authors: list[dict[str, Any]] | None = Field(None, description=NOTION_AUTHORS_DESCRIPTION)
    data: dict[str, Any] | None = Field(None, description="Where the new page was created")
    event_id: str | None = Field(None, description=EVENT_ID_DESCRIPTION)
    event_type: str | None = Field(None, description=EVENT_TYPE_DESCRIPTION)
    page_id: str | None = Field(None, description="ID of the newly created page")
    timestamp: str | None = Field(None, description=TIMESTAMP_DESCRIPTION)
    workspace_id: str | None = Field(None, description=WORKSPACE_ID_DESCRIPTION)
    workspace_name: str | None = Field(None, description=WORKSPACE_NAME_DESCRIPTION)


class NotionPagePropertiesUpdatedPayload(BaseModel):
    """Payload for NOTION_PAGE_PROPERTIES_UPDATED."""

    authors: list[dict[str, Any]] | None = Field(None, description=NOTION_AUTHORS_DESCRIPTION)
    data: dict[str, Any] | None = Field(
        None,
        description="Parent reference plus the list of property IDs that changed",
    )
    event_id: str | None = Field(None, description=EVENT_ID_DESCRIPTION)
    event_type: str | None = Field(None, description=EVENT_TYPE_DESCRIPTION)
    page_id: str | None = Field(None, description="ID of the page whose properties changed")
    timestamp: str | None = Field(None, description=TIMESTAMP_DESCRIPTION)
    workspace_id: str | None = Field(None, description=WORKSPACE_ID_DESCRIPTION)
    workspace_name: str | None = Field(None, description=WORKSPACE_NAME_DESCRIPTION)


class NotionPageContentUpdatedPayload(BaseModel):
    """Payload for NOTION_PAGE_CONTENT_UPDATED."""

    authors: list[dict[str, Any]] | None = Field(None, description=NOTION_AUTHORS_DESCRIPTION)
    data: dict[str, Any] | None = Field(
        None,
        description="Parent reference plus the list of updated blocks",
    )
    event_id: str | None = Field(None, description=EVENT_ID_DESCRIPTION)
    event_type: str | None = Field(None, description=EVENT_TYPE_DESCRIPTION)
    page_id: str | None = Field(None, description="ID of the page whose content changed")
    timestamp: str | None = Field(None, description=TIMESTAMP_DESCRIPTION)
    workspace_id: str | None = Field(None, description=WORKSPACE_ID_DESCRIPTION)
    workspace_name: str | None = Field(None, description=WORKSPACE_NAME_DESCRIPTION)
