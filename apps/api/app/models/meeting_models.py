"""What the model writes about a meeting."""

from pydantic import BaseModel, ConfigDict, Field


class MeetingBrief(BaseModel):
    """A briefing, and what the user wants beyond it."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(description="The briefing, ready to send")
    work: str = Field(description="What the user's own words ask for that the facts cannot give")
