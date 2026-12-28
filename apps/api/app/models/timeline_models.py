"""The timeline's stored entry, and what the code that does the work says about how it went."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.constants.timeline import TIMELINE_ERROR_MAX_CHARS, Kind, Result, Who, Why
from app.models.document_models import OwnedDocument


class ValueMoved(BaseModel):
    """A column's value before and after a change; None on the side where there was none."""

    model_config = ConfigDict(extra="ignore")

    was: JsonValue = Field(default=None, validation_alias="from")
    now: JsonValue = Field(default=None, validation_alias="to")


class EntryDetails(BaseModel):
    """What an entry keeps besides its columns, as each writer spells it."""

    model_config = ConfigDict(extra="ignore")

    #: Counts and names, from the work itself.
    about: dict[str, JsonValue] = Field(default_factory=dict)
    code: str | None = None
    message: str | None = None
    #: A plain change: the values it moved, and the columns touched but never copied.
    values: dict[str, ValueMoved] = Field(default_factory=dict)
    changed: list[str] = Field(default_factory=list)
    #: How many entries this one stands for.
    folded: int = 1


class TimelineEntry(OwnedDocument):
    """One entry as stored."""

    id: int
    at: datetime
    what: str
    who: Who
    on_id: str | None = None
    on_name: str | None = None
    result: Result
    why: Why | None = None
    key: str
    cause: str | None = None
    due_at: datetime | None = None
    ends_by: datetime | None = None
    ended_at: datetime | None = None
    tries: int = 1
    details: dict[str, JsonValue] = Field(default_factory=dict)

    @property
    def told(self) -> EntryDetails:
        """The details, read."""
        return EntryDetails.model_validate(self.details)


@dataclass(frozen=True)
class Outcome:
    """How a piece of work ended. Build one with done, nothing, refused, failed or unconfirmed."""

    result: Result
    why: Why | None = None
    #: Counts and names worth reading later; never message text or a secret.
    about: Mapping[str, JsonValue] = field(default_factory=dict)
    #: The error's own code and words, for a reason of our own to be checked against.
    code: str | None = None
    message: str | None = None
    #: The job's own result, where something reads it from the queue; the timeline does not keep it.
    returned: object = None

    @property
    def details(self) -> dict[str, JsonValue]:
        """What the entry keeps besides its result and reason."""
        return {
            **({"about": dict(self.about)} if self.about else {}),
            **({"code": self.code} if self.code else {}),
            **({"message": self.message[:TIMELINE_ERROR_MAX_CHARS]} if self.message else {}),
        }


def done(**about: JsonValue) -> Outcome:
    """It happened."""
    return Outcome(Result.DONE, about=about)


def nothing(why: Why, **about: JsonValue) -> Outcome:
    """It ran and there was nothing to do."""
    return Outcome(Result.NOTHING, why, about=about)


def refused(why: Why, **about: JsonValue) -> Outcome:
    """GAIA would not do it."""
    return Outcome(Result.REFUSED, why, about=about)


def failed(why: Why, message: str | None = None, *, code: str | None = None) -> Outcome:
    """It was tried and did not work."""
    return Outcome(Result.FAILED, why, message=message, code=code)


def unconfirmed(why: Why | None = None, message: str | None = None) -> Outcome:
    """It said it worked, and nothing shows that it did."""
    return Outcome(Result.UNCONFIRMED, why, message=message)


@dataclass(frozen=True)
class Attempt:
    """A piece of work as it starts: what it is, on what, and by when it must have ended."""

    what: Kind
    #: What this one attempt is known by while it runs; unique per user.
    key: str
    who: Who
    on_id: str | None = None
    on_name: str | None = None
    cause: str | None = None
    due_at: datetime | None = None
    #: None while a person holds it, so it can never be taken for dead.
    ends_by: datetime | None = None
    why: Why | None = None
    about: Mapping[str, JsonValue] = field(default_factory=dict)
