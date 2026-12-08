"""
Reminder models for task scheduling system.
"""

from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.constants.reminders import REMINDER_DEFAULT_LIFETIME
from app.constants.scheduling import ScheduleRejection
from app.models.document_models import StoredDocument
from app.models.field_types import Int32, UnassignedObjectIdStr
from app.models.scheduler_models import (
    BaseScheduledTask,
    DeactivationReason,
    ScheduledTaskStatus,
)
from app.utils.schedule import RecurringSchedule
from app.utils.timezone import Timezone

# Use the base scheduler status directly
ReminderStatus = ScheduledTaskStatus

# Statuses of a reminder that will still fire: waiting for its time, or firing now.
ACTIVE_REMINDER_STATUSES = (ReminderStatus.SCHEDULED, ReminderStatus.EXECUTING)


class StaticReminderPayload(BaseModel):
    """What a reminder delivers: the message the user reads."""

    title: str = Field(
        ...,
        description=(
            "Notification title: short and human-readable, like a phone "
            "notification header (e.g. 'Drink water'). Shown directly to the user."
        ),
    )
    body: str = Field(
        ...,
        description=(
            "Notification body: write it as a natural, friendly message the user "
            "reads directly, the way you would text them (e.g. 'time to drink some "
            "water, stay hydrated!'). It is delivered as a push / WhatsApp / email "
            "notification across platforms, so use second person, no IDs, no "
            "internal jargon, no markdown."
        ),
    )


class ReminderModel(BaseScheduledTask):
    """Reminder document model (one-time or recurring)."""

    repeat: str | None = Field(default=None, description="Cron expression for recurring tasks")
    scheduled_at: datetime | None = Field(
        default=None, description="Next scheduled execution time; None never matches the due scan."
    )

    source_conversation_id: str | None = Field(
        default=None,
        description=(
            "The chat that created this reminder. When it fires, the reminder is "
            "delivered back into this conversation (on its own surface) and recorded "
            "in its langgraph thread. None for reminders created outside a chat."
        ),
    )
    timezone: str | None = Field(
        default=None,
        description=(
            "UTC offset (or IANA name) the recurrence is computed in, captured from "
            "the user's time at creation. None falls back to UTC. Lets recurring "
            "reminders re-arm at the right wall-clock hour instead of in UTC."
        ),
    )
    payload: StaticReminderPayload = Field(..., description="What the reminder says")
    pause_reason: DeactivationReason | None = Field(
        default=None,
        description="Why the system paused this reminder; None for a pause the user made.",
    )
    paused_at: datetime | None = Field(
        default=None, description="When the reminder was paused; None while it is not."
    )

    @model_validator(mode="after")
    def _paused_at_only_while_paused(self) -> "ReminderModel":
        if self.paused_at is not None and self.status != ScheduledTaskStatus.PAUSED:
            raise ValueError("paused_at is set only while the reminder is paused")
        return self

    @property
    def recurrence(self) -> str | None:
        return self.repeat

    @property
    def due_at(self) -> datetime | None:
        return self.scheduled_at

    @field_validator("scheduled_at")
    @classmethod
    def scheduled_at_is_timezone_aware(cls, value: datetime | None) -> datetime | None:
        """Read a naive stored time as UTC."""
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value

    @field_serializer("scheduled_at", when_used="json")
    def serialize_scheduled_at(self, value: datetime | None) -> str | None:
        """ISO string for JSON only; python mode keeps the datetime that binds to the column."""
        return value.isoformat() if value is not None else None


class CreateReminderRequest(BaseModel):
    """Request model for creating a new reminder."""

    repeat: RecurringSchedule | None = Field(
        default=None, description="Cron expression for recurring tasks (optional)"
    )
    scheduled_at: datetime | None = Field(
        default=None, description="First execution time (optional, defaults to None)"
    )
    max_occurrences: int | None = Field(
        default=None, description="Maximum number of executions (optional)"
    )
    stop_after: datetime | None = Field(
        default=None,
        description="Stop executing after this date (optional); defaults to 180 days after creation",
    )
    payload: StaticReminderPayload = Field(..., description="The title and body the user reads")
    timezone: str | None = Field(
        default=None,
        description=(
            "IANA name or ±HH:MM offset the schedule runs in (the recurrence "
            "wall-clock zone). None falls back to UTC."
        ),
    )
    source_conversation_id: str | None = Field(
        default=None,
        description="The chat that created the reminder; delivery target when it fires.",
    )

    @field_validator("timezone")
    @classmethod
    def canonicalize_timezone(cls, v: str | None) -> str | None:
        """Persist the canonical zone so re-arm/recovery never reparses a raw value."""
        if v is None:
            return None
        return Timezone.parse(v).value

    @field_validator("scheduled_at")
    @classmethod
    def check_scheduled_at_future(cls, v: datetime | None) -> datetime | None:
        """Treat a naive time as UTC and reject one that has already passed."""
        if v is not None:
            # Ensure timezone-aware datetime
            if v.tzinfo is None:
                v = v.replace(tzinfo=UTC)

            now = datetime.now(UTC)
            if v <= now:
                raise ValueError(
                    "scheduled_at must be in the future. The provided time "
                    f"({v.isoformat()}) has already passed; current time is "
                    f"{now.isoformat()} (UTC). For a relative reminder, pass "
                    "delay_seconds instead of computing a clock time."
                )
        return v

    @field_validator("max_occurrences")
    @classmethod
    def check_max_occurrences(cls, v: int | None) -> int | None:
        """Reject a non-positive occurrence cap."""
        if v is not None and v <= 0:
            raise ValueError("max_occurrences must be greater than 0")
        return v

    @field_validator("stop_after")
    @classmethod
    def check_stop_after_future(cls, v: datetime | None) -> datetime | None:
        """Treat a naive time as UTC and reject a stop_after already in the past."""
        if v is not None:
            # Ensure timezone-aware datetime
            if v.tzinfo is None:
                v = v.replace(tzinfo=UTC)

            if v <= datetime.now(UTC):
                raise ValueError("stop_after must be in the future")
        return v

    @model_validator(mode="after")
    def default_stop_after(self) -> "CreateReminderRequest":
        """Resolve an omitted stop_after here, so the schedule and the stored reminder get one value."""
        if self.stop_after is None:
            self.stop_after = datetime.now(UTC) + REMINDER_DEFAULT_LIFETIME
        return self

    @field_serializer("scheduled_at", "stop_after", when_used="json")
    def serialize_datetime(self, value: datetime | None) -> str | None:
        """ISO strings for JSON only; python mode keeps native datetimes so a
        model_dump() used to build a row never persists a string date."""
        if value is not None:
            return value.isoformat()
        return None


class CreateReminderToolRequest(BaseModel):
    """Request model for create_reminder_tool with timezone handling and validation."""

    payload: StaticReminderPayload = Field(..., description="The title and body the user reads")
    repeat: RecurringSchedule | None = Field(
        None, description="Cron expression for recurring tasks (optional)"
    )
    scheduled_at: str | None = Field(
        None,
        description="Date/time for when the reminder should run (YYYY-MM-DD HH:MM:SS format)",
    )
    timezone_offset: str | None = Field(
        None,
        description="Timezone offset in (+|-)HH:MM format. Only use if user explicitly mentions a timezone.",
    )
    max_occurrences: int | None = Field(None, description="Maximum number of executions (optional)")
    stop_after: str | None = Field(
        None,
        description="Date/time after which no more runs (YYYY-MM-DD HH:MM:SS format)",
    )
    stop_after_timezone_offset: str | None = Field(
        None,
        description="Timezone offset for stop_after in (+|-)HH:MM format. Only use if user explicitly mentions a timezone.",
    )
    delay_seconds: int | None = Field(
        None,
        description=(
            "Relative delay from NOW, in seconds, for one-off reminders phrased "
            "as 'in N minutes/hours/seconds' (e.g. 'remind me in 1 minute' -> 60). "
            "PREFER this for any relative request: the server computes the absolute "
            "time from the current time, so you never do timezone math. When set, "
            "scheduled_at / timezone_offset are ignored."
        ),
    )
    home_timezone: str | None = Field(
        None,
        description=(
            "User's home timezone (IANA or ±HH:MM), the zone absolute clock times "
            "are interpreted in and the recurrence runs in. None falls back to UTC."
        ),
    )
    source_conversation_id: str | None = Field(
        None, description="The chat that created the reminder; delivery target when it fires."
    )

    @field_validator("max_occurrences")
    @classmethod
    def check_max_occurrences(cls, v: int | None) -> int | None:
        """Reject a non-positive occurrence cap."""
        if v is not None and v <= 0:
            raise ValueError("max_occurrences must be greater than 0")
        return v

    @field_validator("delay_seconds")
    @classmethod
    def check_delay_seconds(cls, v: int | None) -> int | None:
        """Reject a non-positive delay."""
        if v is not None and v <= 0:
            raise ValueError("delay_seconds must be greater than 0")
        return v

    @field_validator("timezone_offset", "stop_after_timezone_offset")
    @classmethod
    def validate_timezone_offset(cls, v: str | None) -> str | None:
        """Validate timezone offset format (+|-)HH:MM"""
        if v is not None:
            import re  # noqa: PLC0415 -- stdlib import kept local to this validator branch

            if not re.match(r"^[+-]\d{2}:\d{2}$", v):
                raise ValueError("Timezone offset must be in (+|-)HH:MM format")
        return v

    @staticmethod
    def _parse_local_datetime(
        raw: str, offset: str | None, home_tz: Timezone, field_name: str
    ) -> datetime:
        """Parse an absolute clock time, localizing to ``offset`` or the home zone.

        A value carrying its own offset is converted to that zone; a naive value
        is stamped with the explicit offset if given, else the user's home zone.
        """
        try:
            dt = datetime.fromisoformat(raw.replace(" ", "T"))
        except ValueError as e:
            raise ValueError(
                f"Invalid {field_name} format: {raw}. Use YYYY-MM-DD HH:MM:SS format. Error: {e}"
            ) from e
        tzinfo = Timezone.parse(offset).tzinfo if offset else home_tz.tzinfo
        return dt.astimezone(tzinfo) if dt.tzinfo is not None else dt.replace(tzinfo=tzinfo)

    def to_create_reminder_request(self) -> "CreateReminderRequest":
        """Convert to CreateReminderRequest with proper datetime handling.

        Absolute clock times with no explicit offset are interpreted in the
        user's HOME zone (IANA, DST-aware); relative delays are measured from
        the server's current instant. The agent never does timezone math.
        """
        home_tz = Timezone.parse(self.home_timezone)

        processed_scheduled_at = None
        if self.delay_seconds is not None:
            # Relative reminder ("in N minutes/seconds"): the absolute instant is
            # simply now + delay, independent of any zone.
            processed_scheduled_at = datetime.now(UTC) + timedelta(seconds=self.delay_seconds)
        elif self.scheduled_at:
            processed_scheduled_at = self._parse_local_datetime(
                self.scheduled_at, self.timezone_offset, home_tz, "scheduled_at"
            )

        processed_stop_after = None
        if self.stop_after:
            processed_stop_after = self._parse_local_datetime(
                self.stop_after, self.stop_after_timezone_offset, home_tz, "stop_after"
            )

        # Recurrence wall-clock zone: an explicitly stated offset wins, else the
        # user's home zone (None only if the agent config had no zone -> UTC).
        reminder_timezone = self.timezone_offset or self.home_timezone

        return CreateReminderRequest(
            payload=self.payload,
            repeat=self.repeat,
            scheduled_at=processed_scheduled_at,
            max_occurrences=self.max_occurrences,
            stop_after=processed_stop_after,
            timezone=reminder_timezone,
            source_conversation_id=self.source_conversation_id,
        )


class UpdateReminderRequest(BaseModel):
    """Request model for updating an existing reminder."""

    repeat: RecurringSchedule | None = Field(
        None, description="Cron expression for recurring tasks"
    )
    scheduled_at: datetime | None = Field(None, description="Next execution time")
    status: ReminderStatus | None = Field(None, description="Current status")
    max_occurrences: int | None = Field(None, description="Maximum number of executions")
    stop_after: datetime | None = Field(None, description="Stop executing after this date")
    payload: StaticReminderPayload | None = Field(None, description="Task-specific data (optional)")

    @field_validator("scheduled_at", "stop_after")
    @classmethod
    def ensure_timezone_aware(cls, v: datetime | None) -> datetime | None:
        """Ensure datetime fields are timezone-aware (UTC if no timezone)."""
        if v is not None and v.tzinfo is None:
            v = v.replace(tzinfo=UTC)
        return v

    @field_validator("max_occurrences")
    @classmethod
    def check_max_occurrences(cls, v: int | None) -> int | None:
        """Reject a non-positive occurrence cap."""
        if v is not None and v <= 0:
            raise ValueError("max_occurrences must be greater than 0")
        return v

    @field_validator("stop_after")
    @classmethod
    def check_stop_after_future(cls, v: datetime | None) -> datetime | None:
        """Treat a naive time as UTC and reject a stop_after already in the past."""
        if v is not None:
            # Ensure timezone-aware datetime
            if v.tzinfo is None:
                v = v.replace(tzinfo=UTC)

            if v <= datetime.now(UTC):
                raise ValueError("stop_after must be in the future")
        return v

    @field_serializer("scheduled_at", "stop_after", when_used="json")
    def serialize_datetime(self, value: datetime | None) -> str | None:
        """ISO strings for JSON only; python mode (the update_reminder write path)
        keeps native datetimes so the persisted scheduled_at stays a timestamptz
        the recovery scan can compare."""
        if value is not None:
            return value.isoformat()
        return None


class ReminderResponse(BaseModel):
    """Response model for reminder operations.

    ``from_attributes`` so the endpoints can project a ``ReminderModel`` onto
    this without a dict round-trip. Declared here rather than passed at each
    call site: it is a property of this model, not of one conversion.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str = Field(..., description="Reminder ID")
    user_id: str = Field(..., description="User ID who owns this reminder")
    repeat: str | None = Field(None, description="Cron expression for recurring tasks")
    scheduled_at: datetime = Field(..., description="Next scheduled execution time")
    status: ReminderStatus = Field(..., description="Current status")
    occurrence_count: int = Field(
        ..., description="Number of times this reminder has been executed"
    )
    max_occurrences: int | None = Field(None, description="Maximum number of executions")
    stop_after: datetime | None = Field(None, description="Stop executing after this date")
    payload: StaticReminderPayload = Field(..., description="What the reminder says")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")

    @field_serializer("scheduled_at", "stop_after", "created_at", "updated_at")
    def serialize_datetime(self, value: datetime | None) -> str | None:
        """Serialize datetime fields to ISO format strings."""
        if value is not None:
            return value.isoformat()
        return None


class CronValidationResponse(BaseModel):
    """Result of validating a cron expression."""

    expression: str = Field(..., description="The cron expression that was checked")
    valid: bool = Field(
        ..., description="Whether the expression is an acceptable recurring schedule"
    )
    next_runs: list[str] = Field(
        default_factory=list,
        description="ISO timestamps of the next few runs; empty unless the expression is valid",
    )
    error: str | None = Field(
        default=None, description="Why the expression is not an acceptable schedule"
    )
    reason: ScheduleRejection | None = Field(
        default=None, description="Machine-readable reason the expression was refused"
    )


class ReminderCreation(NamedTuple):
    """The reminder a create request resolved to; created is False when an identical active one already existed."""

    reminder_id: str
    created: bool


# Repository persistence models


class ReminderDocument(ReminderModel, StoredDocument):
    """A stored reminder; extends ReminderModel so it doubles as the read model."""

    # Resolve the ReminderModel.id (str | None) vs StoredDocument.id (str) diamond:
    # a stored reminder always carries its id.
    id: UnassignedObjectIdStr = ""


class ReminderUpdate(BaseModel):
    """Partial ``$set`` update for a reminder — the fields the update and
    scheduler-status paths mutate. All optional, ``extra="forbid"``.

    ``validate_assignment`` because the reminder tool builds this by assigning
    one field at a time (only touched fields land in ``model_fields_set``, which
    is what the repository's ``exclude_unset`` update relies on). Without it,
    assignment would skip the coercion the constructor performs and write an
    unconverted value straight to the database.
    """

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    repeat: RecurringSchedule | None = None
    scheduled_at: datetime | None = None
    status: ReminderStatus | None = None
    max_occurrences: Int32 | None = None
    stop_after: datetime | None = None
    payload: StaticReminderPayload | None = None
    occurrence_count: Int32 | None = None
    timezone: str | None = None
    pause_reason: DeactivationReason | None = None
