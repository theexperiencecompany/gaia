"""One mail of the user's inbox as it was sorted, and what the model says of it."""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.constants.mail_groups import MailGroup, ReplyKind
from app.models.document_models import OwnedDocument
from app.models.field_types import Int32, NonBlankStr


class SortedMailDocument(OwnedDocument):
    """A mail and the group it is in."""

    message_id: NonBlankStr
    thread_id: NonBlankStr
    #: The mailbox it is in; None is the primary one.
    account_id: str | None = None
    from_name: str
    from_address: str
    subject: str
    snippet: str
    received_at: datetime
    mail_group: MailGroup
    #: What a customer asks, in the same words for everyone who asks it; None when nothing.
    question: str | None = None
    answered_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SortedMailUpdate(BaseModel):
    """The one thing that changes about a sorted mail."""

    model_config = ConfigDict(extra="forbid")

    answered_at: datetime | None = None


class MailPlace(BaseModel):
    """What the model makes of one mail."""

    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="The mail's number")
    group: MailGroup
    question: str = Field(
        description='customers only: what they ask, put after "asked", like "if export is broken"; '
        "empty when they ask nothing, and in every other group"
    )


class MailPlaces(BaseModel):
    """One answer about up to a call's worth of mails."""

    model_config = ConfigDict(extra="forbid")

    mails: list[MailPlace]


class SameAnswer(BaseModel):
    """The one answer for everyone who asked the same."""

    model_config = ConfigDict(extra="forbid")

    is_known: bool = Field(
        description="Whether what you were given answers it. False when you would have to guess"
    )
    body: str = Field(
        description="is_known: the reply everyone gets, with no greeting; empty otherwise"
    )
    subject: str = Field(description="What it is about, in a few words")
    because: str = Field(
        description="Where the answer comes from, as one short sentence; empty when that is plain"
    )


class ReplyHabit(OwnedDocument):
    """How the user takes one kind of reply GAIA writes for them."""

    kind: ReplyKind
    #: Yeses in a row to one sent as GAIA wrote it.
    streak: Int32 = 0
    #: GAIA sends these without asking; only the user turns it on.
    is_auto: bool = False
    #: How many it sent by itself.
    auto_sent: Int32 = 0
    #: They said no to the offer, or turned it off, so it is not offered again.
    declined_at: datetime | None = None


class ReplyHabitUpdate(BaseModel):
    """What the user decides about a kind of reply."""

    model_config = ConfigDict(extra="forbid")

    is_auto: bool
    declined_at: datetime | None
