"""The user's briefing settings: when briefs run, which edition families draw, and the off-switch's conflicts."""

from datetime import datetime, time
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.constants.briefing import (
    DAILY_BRIEFING_HOUR,
    BriefChannel,
    BriefingKind,
    DailyBriefDays,
    EditionChoice,
    EditionFamily,
)
from app.constants.workflows import WorkflowDelivery
from app.schemas.common import ResponseModel
from app.schemas.errors import ErrorEnvelope


class DailyBriefSettings(BaseModel):
    """The daily brief: whether it runs, on which weekdays, its local hour and its channels."""

    enabled: bool
    days: DailyBriefDays
    hour: int = Field(ge=0, le=23)
    channels: list[BriefChannel] = Field(
        description="Where the daily brief goes beyond in-app, which it always reaches"
    )


class WeeklyBriefSettings(BaseModel):
    """The Sunday weekly digest: whether it runs and its channels."""

    enabled: bool
    channels: list[BriefChannel] = Field(
        description="Where the weekly digest goes beyond in-app, which it always reaches"
    )


def _default_daily() -> DailyBriefSettings:
    return DailyBriefSettings(
        enabled=True,
        days=DailyBriefDays.EVERY_DAY,
        hour=DAILY_BRIEFING_HOUR,
        channels=[BriefChannel.EMAIL, BriefChannel.CHAT],
    )


def _default_weekly() -> WeeklyBriefSettings:
    return WeeklyBriefSettings(enabled=True, channels=[BriefChannel.EMAIL])


class BriefingSchedule(BaseModel):
    """When the user wants their briefs and where each kind goes, set per kind."""

    daily: DailyBriefSettings = Field(default_factory=_default_daily)
    weekly: WeeklyBriefSettings = Field(default_factory=_default_weekly)

    @property
    def any_enabled(self) -> bool:
        return self.daily.enabled or self.weekly.enabled

    def channels_for(self, kind: BriefingKind) -> list[BriefChannel]:
        """Return where a brief of kind goes beyond in-app."""
        return self.daily.channels if kind is BriefingKind.DAILY else self.weekly.channels


class BriefingScheduleState(BriefingSchedule, ResponseModel):
    """The stored schedule and whether it runs: briefs on a schedule are a Pro feature."""

    paused_for_plan: bool = Field(
        description="The schedule sends briefs, but none run: the user is not on Pro."
    )
    next_daily_brief_at: datetime | None = Field(
        description="When the next daily brief runs (UTC); None while no daily brief runs."
    )
    has_daily_brief: bool = Field(description="The schedule runs a daily brief.")
    daily_brief_lands_at: time | None = Field(
        description="The local time the daily brief lands, past quiet hours; None without one."
    )


#: Where a workflow's results can go once there is no brief to hold them.
BriefFreeDelivery = Literal[WorkflowDelivery.NOW, WorkflowDelivery.SILENT]


class BriefingScheduleUpdate(BaseModel):
    """A new briefing schedule, both kinds whole; turning every brief off also says where brief-delivery workflows go."""

    daily: DailyBriefSettings
    weekly: WeeklyBriefSettings
    workflow_deliveries: dict[str, BriefFreeDelivery] = Field(
        default_factory=dict,
        description="New delivery per workflow id, for workflows that deliver to the brief",
    )

    @model_validator(mode="after")
    def deliveries_only_when_turning_off(self) -> "BriefingScheduleUpdate":
        """Refuse new deliveries unless every brief is being turned off."""
        if self.workflow_deliveries and (self.daily.enabled or self.weekly.enabled):
            raise ValueError(
                "workflow_deliveries is only accepted when daily and weekly are both off"
            )
        return self

    @property
    def schedule(self) -> BriefingSchedule:
        return BriefingSchedule(daily=self.daily, weekly=self.weekly)


class BriefingEdition(BaseModel):
    """One daily edition family, and where the user put it."""

    family: EditionFamily
    name: str
    choice: EditionChoice


class BriefingEditions(BaseModel):
    """Every daily edition family a brief can draw, and where the user put each."""

    editions: list[BriefingEdition]


class BriefingEditionsUpdate(BaseModel):
    """Where the user puts each daily edition family; a family not named stays in the rotation."""

    choices: dict[str, EditionChoice]


class BriefDeliveryWorkflow(BaseModel):
    """A workflow whose results wait for the brief."""

    id: str
    title: str


class BriefDeliveryWorkflowsConflict(ErrorEnvelope):
    """The 409 body when briefs cannot turn off: the workflows still delivering to the brief."""

    workflows: list[BriefDeliveryWorkflow]
