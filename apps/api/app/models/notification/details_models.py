"""What a notification is about: one model per kind, told apart by the kind every one carries.

An id naming a task, approval or conversation is None once that row is
deleted: the notification is history and outlives it.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.constants.notifications import NotificationKind
from app.models.brief_view_models import BriefEditionNotification, BriefNoteNotification


class TaskNotification(BaseModel):
    """A notification about one task: its run's result, or what it needs."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.TASK]
    task_id: str | None


class IntegrationExpiredNotification(BaseModel):
    """An integration whose connection expired, and how many tasks it paused."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.INTEGRATION_EXPIRED]
    integration_id: str
    paused_workflows: int = Field(ge=0)


class SystemWorkflowsProvisionedNotification(BaseModel):
    """Connecting an integration set up its built-in tasks."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.SYSTEM_WORKFLOWS_PROVISIONED]
    integration_display_name: str


class MemoryReadyNotification(BaseModel):
    """The user's memory was seeded from their past conversations."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.MEMORY_READY]


class GmailPersonalizedNotification(BaseModel):
    """GAIA personalised itself from the user's Gmail."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.GMAIL_PERSONALIZED]


class ApprovalNotification(BaseModel):
    """A gated action waiting on the user's approval, in the conversation its card waits in."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.APPROVAL]
    conversation_id: str | None
    approval_id: str | None


class QuestionNotification(BaseModel):
    """A run waiting on the user's answer, in the conversation it asked in."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.QUESTION]
    conversation_id: str | None


#: A notification's details, told apart by their kind.
NotificationDetails = Annotated[
    BriefEditionNotification
    | BriefNoteNotification
    | TaskNotification
    | IntegrationExpiredNotification
    | SystemWorkflowsProvisionedNotification
    | MemoryReadyNotification
    | GmailPersonalizedNotification
    | ApprovalNotification
    | QuestionNotification,
    Field(discriminator="kind"),
]
