"""What a task asks of the user, in the words every surface shows: the page, a message and the brief."""

from datetime import UTC, datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.constants.mail_groups import ReplyKind
from app.models.document_models import OwnedDocument
from app.models.field_types import NonBlankStr
from app.models.hil_models import ApprovalDetail
from app.schemas.common import ResponseModel


class AskFact(ResponseModel):
    """A few words of an ask the user can check, and where GAIA read them."""

    model_config = ConfigDict(frozen=True)

    #: As they stand in the ask or its draft, so they can be found there.
    text: str
    #: The words they come from, as they were written.
    said: str
    #: Who wrote them, by name, or the calendar they stand in; None when GAIA knows them of the user.
    said_by: str | None = None
    is_own: bool = False
    said_at: datetime | None = None


class AskMail(ResponseModel):
    """The mail an ask is about, as it came in."""

    model_config = ConfigDict(frozen=True)

    from_name: str
    #: The few words of it that ask.
    said: str
    body: str
    at: datetime | None = None


class AskAction(ResponseModel):
    """One thing GAIA does only once the user allows it."""

    model_config = ConfigDict(frozen=True)

    #: The approval a yes or a no decides.
    id: str
    #: As one line, like "Email dana@northwind.io about the renewal".
    headline: str
    details: list[ApprovalDetail] = Field(default_factory=list)


class AskReply(ResponseModel):
    """One person an answer to many goes to, on the thread they asked in."""

    model_config = ConfigDict(frozen=True)

    name: str
    #: What the greeting calls them.
    call_name: str
    address: str
    account_id: str | None = None
    thread_id: str
    #: How they asked.
    said: str


class AskDraft(ResponseModel):
    """A mail GAIA wrote that goes out when the user says so."""

    model_config = ConfigDict(frozen=True)

    #: Who it goes to by name, as the thread names them, and what they are called in a sentence.
    to_name: str
    call_name: str
    to: list[str]
    cc: list[str] = Field(default_factory=list)
    subject: str
    body: str
    #: Everyone who gets it, each with their own greeting; empty for a mail to one thread.
    replies: list[AskReply] = Field(default_factory=list)
    #: The user changed the words here, and the mail program does not have them yet.
    is_reworded: bool = False


class KeptAsk(OwnedDocument):
    """What GAIA prepared for the user to say yes to, as it is kept on the task."""

    task_id: NonBlankStr
    happened: NonBlankStr
    question: NonBlankStr
    #: Why GAIA wrote or asks it this way; None when that is plain.
    because: str | None = None
    facts: list[AskFact] = Field(default_factory=list)
    mail: AskMail | None = None
    #: None when the question itself is what is asked.
    draft: AskDraft | None = None
    #: What GAIA made, as it told them, when all that is asked is to read it.
    result: str | None = None
    #: A yes agrees to or promises something in the user's name, so it is theirs to weigh by itself.
    commits: bool = False
    #: What a reply does, so yeses to the same kind can be counted; None for what is no reply.
    reply_kind: ReplyKind | None = None
    #: Put off by the user until then.
    remind_at: datetime | None = None
    #: The user said yes: it goes out then, unless they take it back before.
    send_at: datetime | None = None
    #: Why the last yes did not go out, as the user reads it.
    problem: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None

    @model_validator(mode="after")
    def _it_reads_or_sends(self) -> Self:
        if self.draft is not None and self.result is not None:
            raise ValueError("an ask is a mail to send or a result to read, not both")
        if self.send_at is not None and self.draft is None:
            raise ValueError("only a mail can be on its way out")
        return self


class KeptAskUpdate(BaseModel):
    """The parts of an ask that change while its words stay."""

    model_config = ConfigDict(extra="forbid")

    draft: AskDraft | None = None
    remind_at: datetime | None = None
    send_at: datetime | None = None
    problem: str | None = None
