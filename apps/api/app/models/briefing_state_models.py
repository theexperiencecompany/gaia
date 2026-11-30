"""One user's briefing state: their schedule and editions, and what the brief engine keeps between runs."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.constants.briefing import (
    DAILY_BRIEFING_HOUR,
    BriefChannel,
    BriefingBag,
    DailyBriefDays,
    EditionChoice,
)
from app.models.brief_settings_models import (
    BriefingSchedule,
    DailyBriefSettings,
    WeeklyBriefSettings,
)
from app.models.document_models import MongoDocument

StoredFrequency = Literal["daily", "weekdays", "weekly_only", "off"]


class LegacySchedule(BaseModel):
    """A schedule as the previous release stores it: one frequency and the daily hour."""

    frequency: StoredFrequency
    hour: int | None = None


#: The one frequency the previous release stored, as the daily and weekly choice it meant.
_FREQUENCY_KINDS: dict[StoredFrequency, tuple[bool, DailyBriefDays, bool]] = {
    "daily": (True, DailyBriefDays.EVERY_DAY, True),
    "weekdays": (True, DailyBriefDays.WEEKDAYS, True),
    "weekly_only": (False, DailyBriefDays.EVERY_DAY, True),
    "off": (False, DailyBriefDays.EVERY_DAY, False),
}


def schedule_from_frequency(legacy: LegacySchedule) -> BriefingSchedule:
    """Read a schedule stored as one frequency; an existing weekly digest goes by email only."""
    daily_on, days, weekly_on = _FREQUENCY_KINDS[legacy.frequency]
    return BriefingSchedule(
        daily=DailyBriefSettings(
            enabled=daily_on,
            days=days,
            hour=DAILY_BRIEFING_HOUR if legacy.hour is None else legacy.hour,
            channels=[BriefChannel.EMAIL, BriefChannel.CHAT],
        ),
        weekly=WeeklyBriefSettings(enabled=weekly_on, channels=[BriefChannel.EMAIL]),
    )


class BriefingWindDown(BaseModel):
    """The idle ladder: consecutive idle days, the last day counted, when the brief
    wound down (None while it is still running), and when it last asked about a goal."""

    idle_days: int = Field(default=0, ge=0)
    date: str | None = None
    wound_down_since: datetime | None = None
    #: When a brief last asked whether the user's remembered goal is still live.
    goal_asked_at: datetime | None = None


class DayZeroHello(BaseModel):
    """When and where GAIA's first text after a platform link went out."""

    sent_at: datetime
    platform: str


class ShuffleBag(BaseModel):
    """One pass of a per-user shuffle bag (``app/services/briefing/shuffle_bag.py``):
    the pass's order and how many of it have been drawn."""

    order: list[str]
    index: int = Field(ge=0)


class BagDraw(BaseModel):
    """Today's member of one shuffle bag and the state that continues its pass."""

    model_config = ConfigDict(frozen=True)

    bag: BriefingBag
    member: str
    next_state: ShuffleBag


class BriefingStateDocument(MongoDocument):
    """A user's briefing state as stored in briefing_state; a user with no row has every default.

    editions is keyed by family name, not EditionFamily: a stored family may since have
    been retired, and its row must still read.
    """

    user_id: str
    schedule: BriefingSchedule = Field(default_factory=BriefingSchedule)
    #: Daily edition families taken out of the rotation or favourited; an absent family is on.
    editions: dict[str, EditionChoice] = Field(default_factory=dict)
    wind_down: BriefingWindDown | None = None
    day_zero_hello: DayZeroHello | None = None
    shuffle_bags: dict[BriefingBag, ShuffleBag] = Field(default_factory=dict)

    @field_validator("schedule", mode="before")
    @classmethod
    def _per_kind(cls, stored: object) -> object:
        """Read a schedule the previous release saved as one frequency as its per-kind choice."""
        if isinstance(stored, dict) and "daily" not in stored and "frequency" in stored:
            return schedule_from_frequency(LegacySchedule.model_validate(stored))
        return stored


class BriefingStateUpdate(BaseModel):
    """The settings a user replaces whole; the engine's own state has named writers."""

    model_config = ConfigDict(extra="forbid")

    schedule: BriefingSchedule | None = None
    editions: dict[str, EditionChoice] | None = None
