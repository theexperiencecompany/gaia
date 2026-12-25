"""What the Inbox desk's page shows beside its tasks: the rest of the mail, and which replies go by themselves."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.constants.mail_groups import MailGroup, ReplyKind
from app.schemas.common import ResponseModel


class InboxMail(ResponseModel):
    """One mail that needs no task of its own."""

    id: str
    from_name: str
    subject: str
    snippet: str
    received_at: datetime
    url: str = Field(description="The mail in Gmail")


class InboxGroup(ResponseModel):
    """The mail of one kind, newest first."""

    group: MailGroup
    mails: list[InboxMail]


class InboxMailResponse(ResponseModel):
    """The user's recent mail in groups; a group with none is left out."""

    groups: list[InboxGroup]


class ReplyHabitResponse(ResponseModel):
    """One kind of reply GAIA writes, and whether it sends those by itself."""

    kind: ReplyKind
    streak: int = Field(description="Yeses in a row to one sent as GAIA wrote it")
    is_auto: bool
    auto_sent: int
    is_offered: bool = Field(description="Enough yeses to offer that GAIA sends these itself")


class ReplyHabitsResponse(ResponseModel):
    """Every kind of reply that may go by itself."""

    habits: list[ReplyHabitResponse]


class ReplyHabitRequest(BaseModel):
    """The user's word on a kind of reply; false also answers the offer with a no."""

    model_config = ConfigDict(extra="forbid")

    is_auto: bool
