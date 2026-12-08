"""Model for the persistent browser-task history (the ``browser_tasks`` collection)."""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.constants.browser import BrowserEnd, BrowserSessionStatus
from app.constants.chat import ConversationSource
from app.models.document_models import UserScopedDocument
from app.models.field_types import Int32


class BrowserTaskDocument(UserScopedDocument):
    """One finished browser task: what was asked, how it ended, and enough to
    rebuild its recap. ``session_id`` + ``steps`` locate the step screenshots in
    R2, so the history can replay a task long after the live session is gone.
    ``step_goals`` captions each frame ("what's going on"), aligned to steps 1..N.
    """

    conversation_id: str
    task: str
    status: BrowserSessionStatus
    success: bool
    #: Why the browser was released; None for records written before this was kept.
    end: BrowserEnd | None = None
    #: The registrable domain of the last step only the user could take there; None when it met none.
    handoff_domain: str | None = None
    #: Released while that step still waited on the user (paused unanswered): the site is held.
    user_step_waiting: bool = False
    session_id: str
    steps: Int32 = 0
    #: Browser actions executed, Jev's and the agent's: the work the run did. A step
    #: is one card, and one Jev burst of many actions is one step.
    actions: Int32 = 0
    step_goals: list[str] = Field(default_factory=list)
    # The screenshots that actually reached R2, in step order. Recorded rather
    # than derived: an upload can fail, and a guessed URL renders as a broken
    # image in history forever.
    step_screenshots: list[str] = Field(default_factory=list)
    # Where the task was started from; None when no surface started it.
    source: ConversationSource | None = None
    replay_url: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class BrowserTaskUpdate(BaseModel):
    """Task records are write-once; no typed updates."""

    model_config = ConfigDict(extra="forbid")
