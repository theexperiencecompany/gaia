"""What a watch keeps of its source from one look to the next: where it reads, and what it has seen."""

from pydantic import BaseModel, ConfigDict, Field


class WatchSpot(BaseModel):
    """A line a watch reads, as it stood when it was last sure of it.

    No address into the page is kept: the line is found again as the one most like this, by what
    stands around it, so a new build of the site does not lose it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str
    path: str
    names: list[str] = Field(default_factory=list)
    heading: str = ""
    #: The shapes of the lines just before and after it, nearest last and nearest first.
    before: list[str] = Field(default_factory=list)
    after: list[str] = Field(default_factory=list)
    #: The shapes of the lines that share its row.
    beside: list[str] = Field(default_factory=list)
    #: Which of the numbers in it is the one watched.
    number: int = 0
    #: Every line that could then be taken for it, itself among them, in order.
    alike: list[str] = Field(default_factory=list)


class WatchPick(BaseModel):
    """What a watch reads on its source: lines that say a value, or one of its lists."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    #: What the page was about when it was last sure.
    title: str = ""
    spots: list[WatchSpot] = Field(default_factory=list)
    #: Where the entries of a watched list stand; None when it reads a value.
    list_path: str | None = None
