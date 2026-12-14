"""Items waiting for the user's next brief."""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.constants.briefing import BriefItemSource
from app.models.document_models import UserScopedDocument

#: The sources whose item may name the workflow or todo that held it: a held ask names the run that asked.
_WORKFLOW_SOURCES = frozenset({BriefItemSource.WORKFLOW, BriefItemSource.ASK})
_TODO_SOURCES = frozenset({BriefItemSource.TODO, BriefItemSource.ASK})


class PendingBriefItemDocument(UserScopedDocument):
    """A result that can wait, held for the user's next brief instead of being pushed.

    Written by a workflow whose delivery is brief, or by a tracked todo's run. The
    brief collects the items written since it last ran; workflow_id or todo_id and
    source_title name the workflow or todo, text is the already-written result and
    conversation_id is where the full run lives.
    """

    source: BriefItemSource
    #: None once the workflow is deleted; its title still names it.
    workflow_id: str | None = None
    #: None once the todo is deleted; its title still names it.
    todo_id: str | None = None
    source_title: str
    conversation_id: str
    text: str
    #: The question a held ask stands for; the item goes with it once the user answers.
    ask_wait_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def _only_the_source_names_its_item(self) -> "PendingBriefItemDocument":
        if self.workflow_id is not None and self.source not in _WORKFLOW_SOURCES:
            raise ValueError("workflow_id belongs to a workflow's item")
        if self.todo_id is not None and self.source not in _TODO_SOURCES:
            raise ValueError("todo_id belongs to a todo's item")
        if (self.ask_wait_id is not None) is not (self.source is BriefItemSource.ASK):
            raise ValueError("ask_wait_id belongs to an ask's item, and an ask's item has one")
        return self

    @property
    def source_id(self) -> str | None:
        """Return the id of the workflow or todo that held the item, while it exists."""
        return self.workflow_id or self.todo_id


class PendingBriefItemUpdate(BaseModel):
    """Pending brief items are written once and never patched."""

    model_config = ConfigDict(extra="forbid")
