"""What a watch keeps of its source from one look to the next: where it reads, and what it has seen."""

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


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


class WatchMemory(BaseModel):
    """What a watch remembers between two looks, beside what it has seen."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pick: WatchPick = WatchPick()
    #: What was asked for is true already and was told, so only its next time counts.
    is_true: bool = False
    #: The pages on which nothing was found, by what they say, so none is asked about twice a day.
    puzzled_by: list[str] = Field(default_factory=list)
    #: How long lines new elsewhere wait before they are asked about; it grows while they mean nothing.
    ask_gap_minutes: int = 0
    asked_at: AwareDatetime | None = None
    ask_after: AwareDatetime | None = None
    #: When what the server sends was last held against what a browser shows.
    drawn_at: AwareDatetime | None = None
    #: When it was last looked for elsewhere, its own place being lost.
    sought_at: AwareDatetime | None = None
    #: How often it lost sight in the last days, so a site that comes and goes is not told each time.
    lost_sight: int = 0
    lost_sight_at: AwareDatetime | None = None


class WatchKept(BaseModel):
    """All a watch keeps from one look to the next."""

    memory: WatchMemory
    #: Everything it has seen on its source, packed.
    seen: bytes
