"""What the model writes about a meeting."""

from pydantic import BaseModel, ConfigDict, Field


class MeetingBrief(BaseModel):
    """A briefing, and what the user wants beyond it."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(description="The briefing, ready to send")
    work: str = Field(description="What the user's own words ask for that the facts cannot give")


class EventBrief(BaseModel):
    """Which mail is about an event with nobody on the invite, and the briefing that mail makes possible."""

    model_config = ConfigDict(extra="forbid")

    mail: list[int] = Field(description="Numbers of the mails about this very event; [] for none")
    brief: MeetingBrief | None = Field(description="null when no mail is about it")
