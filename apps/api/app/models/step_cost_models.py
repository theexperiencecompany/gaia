"""What a payment costs, as it is kept with the call that makes it."""

from pydantic import BaseModel, ConfigDict, Field


class StepCost(BaseModel):
    """The price of one step, every amount of it read on the page it is paid on."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    #: What is paid in all, as it is written: "$23.40".
    total: str
    #: What it is made of: "$19 for the marble run", "$4.40 delivery".
    parts: list[str] = Field(default_factory=list)
    paid_with: str | None = None
    #: The most the user said it may cost, as the executor understood them.
    limit: str | None = None
