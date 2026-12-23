"""What the desk's two questions to the model come back as, and what it remembers of a sender."""

from datetime import date
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.document_models import OwnedDocument
from app.models.field_types import Int32, NonBlankStr


class MailKind(StrEnum):
    """What the desk does with a thread."""

    REPLY = "reply"
    WAITING = "waiting"
    ACT = "act"
    FYI = "fyi"
    NOTHING = "nothing"

    @property
    def is_followed(self) -> bool:
        """Whether the thread gets a task of its own."""
        return self in (MailKind.REPLY, MailKind.WAITING, MailKind.ACT)


class SortedThread(BaseModel):
    """What the model makes of one thread."""

    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="The thread's number")
    kind: MailKind
    title: str = Field(description='"<who> · <what>", like "Priya · pitch deck"')
    act_by: date | None = Field(description="The day the mail says the user must act by")
    finding: str = Field(
        description="A line for the morning brief when the mail puts an event, a deadline or a change to one on the user's calendar; empty otherwise"
    )
    work: str = Field(
        description="What GAIA should change in a connected app because of this mail, with every fact; empty when nothing"
    )


class SortedMail(BaseModel):
    """One answer about up to a call's worth of threads."""

    model_config = ConfigDict(extra="forbid")

    threads: list[SortedThread]


class SenderNote(BaseModel):
    """What the desk concludes about a sender."""

    model_config = ConfigDict(extra="forbid")

    address: str
    treatment: str = Field(
        description='What their mail is and how it is treated, like "build notifications; count only"'
    )
    line: str = Field(
        description='The same for the user, like "GitHub notifications are low priority"'
    )


class ListItem(BaseModel):
    """Something the user wants on their own list."""

    model_config = ConfigDict(extra="forbid")

    title: str
    due: date | None


class DeskReport(BaseModel):
    """The rest of the morning's findings, over every account."""

    model_config = ConfigDict(extra="forbid")

    fyi: list[str]
    senders: list[SenderNote]
    suggestion: str
    list_items: list[ListItem]
    rules_left: list[str]


class MailSender(OwnedDocument):
    """A sender who writes often, and what the desk makes of them."""

    address: NonBlankStr
    first_seen: date
    last_seen: date
    #: Days they were counted on, and messages over all of them.
    days: Annotated[Int32, Field(gt=0)]
    mails: Annotated[Int32, Field(gt=0)]
    treatment: str | None = None
    suggested_on: date | None = None

    @model_validator(mode="after")
    def _seen_first_before_last(self) -> Self:
        if self.first_seen > self.last_seen:
            raise ValueError("a sender cannot be seen last before they were seen first")
        return self


class MailSenderUpdate(BaseModel):
    """What the desk came to about a sender."""

    model_config = ConfigDict(extra="forbid")

    treatment: str | None = None
    suggested_on: date | None = None
