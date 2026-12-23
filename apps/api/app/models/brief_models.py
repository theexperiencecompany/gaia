"""Items waiting for the user's next brief."""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.constants.briefing import BriefItemSource
from app.models.document_models import UserScopedDocument


class PendingBriefItemDocument(UserScopedDocument):
    """A result that can wait, held for the user's next brief instead of being pushed.

    Written by the run of a task that reports in the brief. The brief collects the items written
    since it last ran; task_id and source_title name the task, text is the already-written result
    and conversation_id is where the full run lives.
    """

    source: BriefItemSource
    #: The task whose run it was; None once the task is deleted, its title still names it.
    task_id: str | None = None
    source_title: str
    conversation_id: str
    text: str
    #: The question a held ask stands for; the item goes with it once the user answers.
    ask_wait_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def _only_the_source_names_its_item(self) -> "PendingBriefItemDocument":
        if (self.ask_wait_id is not None) is not (self.source is BriefItemSource.ASK):
            raise ValueError("ask_wait_id belongs to an ask's item, and an ask's item has one")
        return self


class PendingBriefItemUpdate(BaseModel):
    """Pending brief items are written once and never patched."""

    model_config = ConfigDict(extra="forbid")
