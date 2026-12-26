"""What is going on for a user right now, as a new chat greets them with it."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field


class MomentKind(StrEnum):
    EVENT = "event"
    REMINDER = "reminder"
    MAIL = "mail"
    ALL_CLEAR = "all_clear"


class EventMoment(BaseModel):
    """A meeting that is on, or about to start."""

    kind: Literal[MomentKind.EVENT] = MomentKind.EVENT
    title: str
    starts_at: datetime
    ends_at: datetime


class ReminderMoment(BaseModel):
    """A reminder about to go off."""

    kind: Literal[MomentKind.REMINDER] = MomentKind.REMINDER
    title: str
    due_at: datetime


class MailMoment(BaseModel):
    """Mail the user owes an answer to."""

    kind: Literal[MomentKind.MAIL] = MomentKind.MAIL
    count: int = Field(ge=1, description="How many threads wait on the user")
    sender: str | None = Field(description="Who wrote the one last touched, when its todo says")


class AllClearMoment(BaseModel):
    """The user finished something today, and nothing is left of the day."""

    kind: Literal[MomentKind.ALL_CLEAR] = MomentKind.ALL_CLEAR


Moment = Annotated[
    EventMoment | ReminderMoment | MailMoment | AllClearMoment, Field(discriminator="kind")
]


class MomentResponse(BaseModel):
    moment: Moment | None = Field(
        description="The one thing worth opening on; null when nothing is known, never a guess"
    )
