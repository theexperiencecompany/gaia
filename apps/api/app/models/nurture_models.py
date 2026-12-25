from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.models.document_models import OwnedDocument
from app.models.field_types import NonBlankStr
from shared.py.analytics.catalog.onboarding import WhyLeftReason


class NurtureStepStatus(StrEnum):
    """What happened to a nurture step for one user."""

    SENT = "sent"
    SKIPPED = "skipped"


class NurtureHistoryEntry(BaseModel):
    """One recorded step outcome, as UserRepository.record_nurture_step writes it."""

    step: str
    at: datetime
    status: NurtureStepStatus


class NurtureState(BaseModel):
    """The users.nurture subdocument: steps done for good, plus the send history the caps read."""

    completed_steps: list[str] = Field(default_factory=list)
    history: list[NurtureHistoryEntry] = Field(default_factory=list)


class WhyLeftDocument(OwnedDocument):
    """A user's answer link for "What stopped you?", and the answer once given."""

    token: NonBlankStr
    reason: WhyLeftReason | None = None
    created_at: datetime | None = None


class WhyLeftUpdate(BaseModel):
    """The one write after the link is minted: the answer."""

    model_config = ConfigDict(extra="forbid")

    reason: WhyLeftReason | None = None
