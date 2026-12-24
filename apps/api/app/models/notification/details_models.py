"""What a notification is about: one model per kind, told apart by the kind every one carries.

An id naming a todo, workflow, reminder, approval or conversation is None once that row is
deleted: the notification is history and outlives it.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.constants.notifications import NotificationKind
from app.models.brief_view_models import BriefEditionNotification, BriefNoteNotification


class TodoNotification(BaseModel):
    """A notification about one todo: its run's result, or what its health check found."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.TODO]
    todo_id: str | None


class TodoFailedNotification(BaseModel):
    """A scheduled todo that stopped after using up its attempts."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.TODO_FAILED]
    todo_id: str | None
    retry_count: int = Field(ge=1)


class TodoTriggerFiredNotification(BaseModel):
    """An event a todo's trigger subscription watches fired."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.TODO_TRIGGER_FIRED]
    todo_id: str | None
    subscription_id: str


class DormantTodosNotification(BaseModel):
    """The digest of the user's todos left idle."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.DORMANT_TODOS]
    todo_count: int = Field(ge=1)


class ReminderNotification(BaseModel):
    """A reminder that came due."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.REMINDER]
    reminder_id: str | None


class WorkflowCompletedNotification(BaseModel):
    """A finished workflow run; its result is in the conversation."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.WORKFLOW_COMPLETED]
    workflow_id: str | None
    conversation_id: str | None


class WorkflowFailedNotification(BaseModel):
    """A workflow run that errored or that a limit stopped."""

    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)

    kind: Literal[NotificationKind.WORKFLOW_FAILED]
    workflow_id: str | None
    error_type: str | None = Field(
        default=None, description="The exception's class name, when the worker saw it."
    )


class WorkflowPausedNotification(BaseModel):
    """A workflow paused until the integrations it needs are connected."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.WORKFLOW_PAUSED]
    workflow_id: str | None
    missing_integrations: list[str] = Field(min_length=1)


class IntegrationExpiredNotification(BaseModel):
    """An integration whose connection expired, and how many workflows it paused."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.INTEGRATION_EXPIRED]
    integration_id: str
    paused_workflows: int = Field(ge=0)


class SystemWorkflowsProvisionedNotification(BaseModel):
    """Connecting an integration set up its system workflows."""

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


class AsksNotification(BaseModel):
    """Several things GAIA's work waits on the user for, told as one message."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.ASKS]


class BrowserStepNotification(BaseModel):
    """A step only the user can take, in the live browser its link opens, asked in the conversation it names."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.BROWSER_STEP]
    conversation_id: str | None


class BriefFailedNotification(BaseModel):
    """A brief that failed every try."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.BRIEF_FAILED]


class HeldResultsNotification(BaseModel):
    """Results held for a brief that will not run, sent now."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.HELD_RESULTS]


class AllowanceNotification(BaseModel):
    """Where the user stands against the month's allowance."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.ALLOWANCE_LOW, NotificationKind.TODOS_PAUSED]


class AgentMessageNotification(BaseModel):
    """What GAIA chose to tell the user, or was asked to."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal[NotificationKind.AGENT_MESSAGE]


#: A notification's details, told apart by their kind.
NotificationDetails = Annotated[
    BriefEditionNotification
    | BriefNoteNotification
    | TodoNotification
    | TodoFailedNotification
    | TodoTriggerFiredNotification
    | DormantTodosNotification
    | ReminderNotification
    | WorkflowCompletedNotification
    | WorkflowFailedNotification
    | WorkflowPausedNotification
    | IntegrationExpiredNotification
    | SystemWorkflowsProvisionedNotification
    | MemoryReadyNotification
    | GmailPersonalizedNotification
    | ApprovalNotification
    | QuestionNotification
    | AsksNotification
    | BrowserStepNotification
    | BriefFailedNotification
    | HeldResultsNotification
    | AllowanceNotification
    | AgentMessageNotification,
    Field(discriminator="kind"),
]
