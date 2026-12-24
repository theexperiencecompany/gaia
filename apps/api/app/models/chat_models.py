from datetime import datetime
from enum import Enum, StrEnum

from pydantic import BaseModel, Field, computed_field

# The channel vocabulary lives in app.constants.chat, a leaf, so
# app.constants.outbound can derive the outbound queue set without the model
# stack. Re-exported here because this is the import site consumers use.
from app.constants.chat import (
    BOT_CONVERSATION_SOURCES,
    SYNC_MAX_CONVERSATIONS,
    UNTITLED_CONVERSATION,
    ConversationSource,
    SourceCategory,
)
from app.models.field_types import NonBlankStr
from shared.py.conversation_wire import ImageData

__all__ = [
    "BOT_CONVERSATION_SOURCES",
    "BatchSyncRequest",
    "ConversationModel",
    "ConversationSource",
    "ConversationSyncItem",
    "ImageData",
    "PinnedUpdate",
    "SourceCategory",
    "StarredUpdate",
    "SystemPurpose",
    "UpdateDescriptionRequest",
]


tool_fields = [
    "calendar_options",
    "calendar_delete_options",
    "calendar_edit_options",
    "email_compose_data",
    "email_fetch_data",
    "email_thread_data",
    "email_sent_data",
    "contacts_data",
    "people_search_data",
    "support_ticket_data",
    "calendar_fetch_data",
    "calendar_list_fetch_data",
    "weather_data",
    "search_results",
    "deep_research_results",
    "notification_data",
    "send_notification_data",
    "briefing_data",
    "memory_data",
    "task_data",
    "todo_data",
    "code_data",
    "google_docs_data",
    "integration_connection_required",
    "connect_options",
    "integration_list_data",
    "device_onboarding_required",
    "device_approval_required",
    "reddit_data",
    "twitter_user_data",
    "twitter_search_data",
    "workflow_draft",
    "workflow_created",
    "artifact_data",
    "artifact_done",
    "screenshot_data",
    "browser_task_data",
    "mcp_app",
]


class ReactionBy(StrEnum):
    """Which mind put a reaction on a message: the instant classifier or the chat model."""

    JEV = "jev"
    CHAT_MODEL = "chat_model"


class SystemPurpose(str, Enum):
    """Why a system-generated conversation was created."""

    EMAIL_PROCESSING = "email_processing"
    REMINDER_PROCESSING = "reminder_processing"
    WORKFLOW_EXECUTION = "workflow_execution"
    #: The seeded Getting-started thread: the user's first screen after onboarding.
    GETTING_STARTED = "getting_started"
    #: The thread GAIA delivers each in-app brief into, one folded card per message.
    BRIEFING = "briefing"
    #: The thread an outside app's calls that need the user's approval are asked in.
    CONNECTED_APPS = "connected_apps"
    #: The thread announcing the user's holo card, seeded with one static message.
    HOLO_CARD = "holo_card"
    #: The thread that keeps what GAIA told the user's phone on its own.
    FROM_GAIA = "from_gaia"
    OTHER = "other"


class SystemPurposed(BaseModel):
    """A conversation's system purpose, which alone decides whether GAIA created it."""

    system_purpose: SystemPurpose | None = None

    @computed_field
    @property
    def is_system_generated(self) -> bool:
        """Whether GAIA created this conversation itself: exactly when it has a system purpose."""
        return self.system_purpose is not None


class ConversationModel(SystemPurposed):
    """A conversation to create: its id and the display/system metadata it starts with."""

    conversation_id: NonBlankStr
    description: str = UNTITLED_CONVERSATION
    is_unread: bool = False
    #: The surface the conversation lives on; it picks the prompt a reply without a newer message is written for.
    source: ConversationSource
    is_onboarding_demo: bool = False


class StarredUpdate(BaseModel):
    """Request to set a conversation's starred flag."""

    starred: bool


class PinnedUpdate(BaseModel):
    """Request to set a conversation's pinned flag."""

    pinned: bool


class UpdateDescriptionRequest(BaseModel):
    """Request to rename a conversation's description."""

    description: str


class ConversationSyncItem(BaseModel):
    """A conversation id and its last-updated timestamp for client sync."""

    conversation_id: str
    last_updated: datetime | None = None


class BatchSyncRequest(BaseModel):
    """Batch of conversation sync items sent by a client to reconcile state."""

    conversations: list[ConversationSyncItem] = Field(max_length=SYNC_MAX_CONVERSATIONS)
