"""Audiences, broadcasts and what Mailroom sends and reads about them."""

from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.constants.broadcasts import (
    DEFAULT_PER_DAY,
    EMAILS_PER_DAY,
    LONGEST_HTML,
    LONGEST_NAME,
    RESERVED_PER_DAY,
    UNSUBSCRIBE_SLOT,
    AudiencePlan,
    BroadcastStatus,
)
from app.constants.platform_links import Platform
from app.models.document_models import StoredDocument
from app.models.field_types import Int32, NonBlankStr
from app.schemas.common import ResponseModel

_Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LONGEST_NAME)
]
_Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
_Html = Annotated[str, StringConstraints(max_length=LONGEST_HTML)]
_Days = Annotated[int, Field(ge=1, le=3650)]
_PerDay = Annotated[int, Field(ge=1, le=EMAILS_PER_DAY - RESERVED_PER_DAY)]


class AudienceRule(BaseModel):
    """Who is in an audience: everyone each part that is set is true of."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    plan: AudiencePlan | None = None
    used_within_days: _Days | None = None
    unused_for_days: _Days | None = None
    joined_within_days: _Days | None = None
    chat_app: Platform | None = None


class AudienceDocument(StoredDocument):
    """A named rule; the people are found each time it is used, never kept."""

    name: NonBlankStr
    rule: AudienceRule
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None


class AudienceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: _Name | None = None
    rule: AudienceRule | None = None


class AudienceRequest(BaseModel):
    """Request body for making or changing an audience."""

    model_config = ConfigDict(extra="forbid")

    name: _Name
    rule: AudienceRule


class AudienceCount(ResponseModel):
    """How many people a rule reaches, before anyone is emailed."""

    #: Would get the email.
    people: int
    #: Fit the rule, but turned news or all email off.
    turned_off: int
    #: Of people: not seen for 90 days.
    long_unseen: int


class BroadcastDocument(StoredDocument):
    """One email to an audience, and how far sending it has got."""

    #: Names the broadcast in links and analytics: lower case, digits and underscores.
    key: NonBlankStr
    name: NonBlankStr
    subject: str = ""
    html: str = ""
    #: What Mailroom's editor needs to open it again; never read here.
    source: dict[str, JsonValue] | None = None
    audience_id: str | None = None
    #: The audience's rule as it was when sending started.
    rule: AudienceRule | None = None
    status: BroadcastStatus = BroadcastStatus.DRAFT
    per_day: Int32 = DEFAULT_PER_DAY
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class _BroadcastContent(BaseModel):
    """What a draft says and who gets it, each part changed by itself."""

    model_config = ConfigDict(extra="forbid")

    subject: _Subject | None = None
    html: _Html | None = None
    source: dict[str, JsonValue] | None = None
    audience_id: str | None = None
    per_day: _PerDay | None = None

    @field_validator("html")
    @classmethod
    def _lets_people_leave(cls, html: str | None) -> str | None:
        if html is not None and UNSUBSCRIBE_SLOT not in html:
            raise ValueError(f"the email must hold {UNSUBSCRIBE_SLOT}")
        return html

    @field_validator("name", "subject", "html", "per_day", check_fields=False)
    @classmethod
    def _is_never_emptied(cls, part: str | int | None) -> str | int:
        if part is None:
            raise ValueError("leave a part out to keep it as it is")
        return part


class BroadcastUpdate(_BroadcastContent):
    """The parts of a draft that can change."""

    name: _Name | None = None

    @model_validator(mode="after")
    def _changes_something(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("name a part to change")
        return self


class BroadcastCreate(_BroadcastContent):
    """Request body for a new draft."""

    name: _Name


class BroadcastSend(BaseModel):
    """Request body for sending: what the person who approved it was shown."""

    model_config = ConfigDict(extra="forbid")

    people: Annotated[int, Field(ge=1)]
    #: The draft's updated_at when they read it.
    updated_at: AwareDatetime


class NextPerson(BaseModel):
    """Someone whose copy is next, and whether the broadcast's rule still describes them."""

    user_id: str
    fits: bool


class BroadcastSummary(ResponseModel):
    """A broadcast in a list."""

    id: str
    key: str
    name: str
    subject: str
    audience_id: str | None
    status: BroadcastStatus
    per_day: int
    waiting: int
    owed: int
    skipped: int
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class BroadcastDetail(BroadcastSummary):
    """A broadcast with what it says."""

    html: str
    source: dict[str, JsonValue] | None
