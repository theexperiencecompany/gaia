"""The waits collection: one waiter to pick back up once the user does what GAIA asked."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.constants.waits import AskAnnouncement, WaitCondition, WaiterKind
from app.models.document_models import UserScopedDocument
from app.models.field_types import NonBlankStr


class WaitKey(BaseModel):
    """Who waits on what: one wait per user, condition, subject and waiter."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    condition: WaitCondition
    subject_id: NonBlankStr
    waiter: WaiterKind
    waiter_id: NonBlankStr


class WaitDocument(UserScopedDocument):
    """A waiter kept until its condition is met or 7 days pass after the latest ask.

    stream_id is the asking run's, so a run still live can be released from what blocked it.
    """

    condition: WaitCondition
    subject_id: NonBlankStr
    subject_name: str
    waiter: WaiterKind
    waiter_id: NonBlankStr
    stream_id: str | None = None
    created_at: datetime
    #: The bot chat a question was sent to (bot_chat_address), where a reply answers it.
    reply_to: str | None = None
    #: The name a question is about, as the user would say it ("WHOOP"): naming it answers it.
    about: str | None = None
    #: The answers a question offered; an answer must be one of them.
    choices: list[str] = Field(default_factory=list)
    #: The integration whose sign-in this question rides with: telling that sign-in covers it.
    connects_integration: str | None = None
    #: Set once a question is queued for the user; it stays through repeat asks, so one wait is told once.
    announcement: AskAnnouncement | None = None
    #: The ask batch holding this ask and since when, while its announcement is claimed.
    announcement_claimed_by: str | None = None
    announcement_claimed_at: datetime | None = None


class WaitUpdate(BaseModel):
    """A repeat ask: the newest name and run replace the kept ones."""

    model_config = ConfigDict(extra="forbid")

    subject_name: str
    stream_id: str | None
    about: str | None = None
    choices: list[str] = Field(default_factory=list)
    connects_integration: str | None = None


class WaitMetPayload(BaseModel):
    """The trigger payload a todo waiter is woken with: GAIA's note on what the user did."""

    message: str


class QuestionAnsweredPayload(BaseModel):
    """The trigger payload of the run a question's answer continues: where it asked, what, and the answer."""

    conversation_id: str
    question: str
    answer: str
