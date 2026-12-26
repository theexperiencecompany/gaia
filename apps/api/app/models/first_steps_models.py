from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class FirstStepKey(StrEnum):
    """The activation checklist, in display order. Mirrored by the web."""

    SAY_HI = "say_hi"
    CONNECT_INTEGRATION = "connect_integration"
    LINK_PLATFORM = "link_platform"
    CREATE_WORKFLOW = "create_workflow"


class FirstStep(BaseModel):
    """One step of the first checklist, and whether the user has done it."""

    key: FirstStepKey
    done: bool = Field(description="Derived server-side from a real signal at read time")


class FirstStepsResponse(BaseModel):
    """The first checklist, which web tabs opened before the four steps still read."""

    steps: list[FirstStep] = Field(description="Every step, in checklist order")
    collapsed: bool = Field(description="Whether the user collapsed the checklist to its header")


class PhoneFirstStepKey(StrEnum):
    """What someone does first, in display order; the web and the phone show the same."""

    SET_UP_GAIA = "set_up_gaia"
    CONNECT_GMAIL = "connect_gmail"
    HAND_OVER_JOB = "hand_over_job"
    CONNECT_CALENDAR = "connect_calendar"
    PICK_BRIEF_TIME = "pick_brief_time"


class PhoneFirstStep(BaseModel):
    """One of the four steps, and whether the user has done it."""

    key: PhoneFirstStepKey
    done: bool = Field(description="Derived server-side from a real signal at read time")


class PhoneFirstStepsResponse(BaseModel):
    """The four steps the web and the phone show."""

    steps: list[PhoneFirstStep] = Field(
        description="The user's four steps in order: Gmail among them if they set up without it, "
        "their calendar if they had it"
    )


class FirstStepsCollapseRequest(BaseModel):
    """The chevron's new state. Both directions persist, so a checklist expanded
    on one device stays expanded on the next."""

    collapsed: bool


class FirstStepsState(BaseModel):
    """The ``users.first_steps`` subdocument — only the collapse is persisted."""

    collapsed: bool = False
    collapsed_at: datetime | None = None
