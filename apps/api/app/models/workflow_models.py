"""What an app is asked to send, and the shapes old chats still hold from tasks."""

from enum import StrEnum
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.models.trigger_configs import TriggerConfigData, TriggerName
from app.schemas.common import ResponseModel

HEX_COLOR_PATTERN = r"^#[0-9a-fA-F]{6}$"


class TriggerType(StrEnum):
    """What started a run, as the conversation log names it."""

    MANUAL = "manual"
    SCHEDULE = "schedule"
    INTEGRATION = "integration"
    SCHEDULED_TODO = "scheduled_todo"
    TODO_TRIGGER = "todo_trigger"


class WorkflowStep(ResponseModel):
    """One step of a task, as an old message shows it."""

    id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        min_length=1,
        description="Identifies the step within its workflow",
    )
    title: str = Field(description="Clear, actionable title for the step")
    category: str = Field(
        default="general",
        description="Category for routing (e.g., gmail, notion, todos, reminders)",
    )
    description: str = Field(description="Detailed description of what this step accomplishes")


class TriggerConfig(BaseModel):
    """What a handler asks an app to send: the event, and its settings for the app."""

    model_config = ConfigDict(extra="forbid")

    trigger_name: TriggerName
    trigger_data: TriggerConfigData
