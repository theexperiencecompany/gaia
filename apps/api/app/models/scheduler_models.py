"""
Base scheduler models for task scheduling system.
"""

from abc import abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_serializer, field_validator

from app.models.field_types import Int32
from app.utils.schedule import RecurringSchedule


class ScheduledTaskStatus(str, Enum):
    """Base status enum for scheduled tasks."""

    SCHEDULED = "scheduled"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PAUSED = "paused"


class DeactivationReason(str, Enum):
    """Why the system paused a reminder or deactivated a workflow.

    An automatic resume only touches tasks carrying the reason it owns, so a task
    the user switched off themselves (no reason) is never silently re-enabled.
    """

    USER_DORMANT = "user_dormant"
    INTEGRATION_EXPIRED = "integration_expired"
    SUBSCRIPTION_LAPSED = "subscription_lapsed"
    #: Set only when a run actually tries and finds the integration missing —
    #: unlike INTEGRATION_EXPIRED (a live connection dying, via Composio
    #: webhook). Not predicted from declared steps at authoring time.
    INTEGRATION_NEVER_CONNECTED = "integration_never_connected"
    #: A stored schedule that breaks the recurring-schedule rule; only the user can fix it.
    INVALID_SCHEDULE = "invalid_schedule"
    #: The owner is no user (the template owner, or a deleted account): it never resumes.
    OWNER_NOT_FOUND = "owner_not_found"
    #: A self-host administrator removed the owner; nothing resumes it automatically.
    MEMBER_REMOVED = "member_removed"
    #: Its trigger type was retired; it moved to the successor and runs once its owner switches it on.
    TRIGGER_RETIRED = "trigger_retired"


class TaskOutcome(str, Enum):
    """What one fire of a scheduled task came to."""

    EXECUTED = "executed"
    FAILED = "failed"
    ENTITLEMENT_BLOCKED = "entitlement_blocked"
    #: The owner's account is being deleted: the occurrence is missed, the series carries on.
    OWNER_LEAVING = "owner_leaving"


class EnqueueOutcome(str, Enum):
    """What arming one occurrence came to; the job id is per occurrence, so a repeat arm is a no-op."""

    ENQUEUED = "enqueued"
    ALREADY_ENQUEUED = "already_enqueued"
    NO_POOL = "no_pool"

    @property
    def armed(self) -> bool:
        return self is not EnqueueOutcome.NO_POOL


class BaseScheduledTask(BaseModel):
    """Base model for any scheduled task; domain models inherit and add their own fields.

    Where a task keeps its schedule is the domain's own (a reminder's columns, a workflow's
    trigger_config), so the scheduler reads it through recurrence and due_at.
    """

    id: str | None = None
    user_id: str = Field(..., description="User ID who owns this task")
    status: ScheduledTaskStatus = Field(
        default=ScheduledTaskStatus.SCHEDULED, description="Current status"
    )
    occurrence_count: Int32 = Field(
        default=0, description="Number of times this task has been executed"
    )
    max_occurrences: Int32 | None = Field(
        default=None, description="Maximum number of executions (optional)"
    )
    stop_after: datetime | None = Field(
        default=None, description="Stop executing after this date (optional)"
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="Creation timestamp",
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="Last update timestamp",
    )

    @property
    @abstractmethod
    def recurrence(self) -> str | None:
        """The cron expression the task repeats on; None for a one-shot."""

    @property
    @abstractmethod
    def due_at(self) -> datetime | None:
        """When the task next fires; None when it has no schedule, so it never matches the due scan."""

    @field_validator("stop_after", "created_at", "updated_at")
    @classmethod
    def ensure_timezone_aware(cls, v: datetime | None) -> datetime | None:
        """Ensure datetime fields are timezone-aware (UTC if no timezone)."""
        if v is not None and v.tzinfo is None:
            v = v.replace(tzinfo=UTC)
        return v

    @field_serializer("stop_after", when_used="json")
    def serialize_schedule_datetime(self, value: datetime | None) -> str | None:
        """ISO strings for JSON only; python mode keeps native
        datetimes so they bind to the timestamptz columns."""
        if value is not None:
            return value.isoformat()
        return None

    @field_serializer("created_at", "updated_at", when_used="json")
    def serialize_audit_datetime(self, value: datetime | None) -> str | None:
        """ISO strings for JSON only; python mode keeps native
        datetimes so they bind to the timestamptz columns."""
        if value is not None:
            return value.isoformat()
        return None


class ScheduleConfig(BaseModel):
    """Configuration for scheduling a task."""

    repeat: RecurringSchedule | None = Field(
        None, description="Cron expression for recurring tasks"
    )
    scheduled_at: datetime | None = Field(None, description="When to first execute the task")
    max_occurrences: int | None = Field(None, description="Maximum number of executions")
    stop_after: datetime | None = Field(None, description="Stop executing after this date")

    @field_validator("max_occurrences")
    @classmethod
    def check_max_occurrences(cls, v: int | None) -> int | None:
        if v is not None and v <= 0:
            raise ValueError("max_occurrences must be greater than 0")
        return v

    @field_validator("scheduled_at", "stop_after")
    @classmethod
    def ensure_timezone_aware(cls, v: datetime | None) -> datetime | None:
        """Ensure datetime fields are timezone-aware (UTC if no timezone)."""
        if v is not None and v.tzinfo is None:
            v = v.replace(tzinfo=UTC)
        return v


class TaskExecutionResult(BaseModel):
    """Result of executing a scheduled task."""

    outcome: TaskOutcome = Field(..., description="What the fire came to")
    message: str | None = Field(None, description="Result message or error details")
    data: dict[str, Any] | None = Field(default=None, description="Additional result data")

    @property
    def success(self) -> bool:
        """Whether the task actually ran to completion."""
        return self.outcome is TaskOutcome.EXECUTED


class _Unset:
    """Sentinel for a TaskRearm field that was not provided — distinct from an
    explicit None, which the recovery scan legitimately writes (a reaped
    non-recurring workflow clears its scheduled_at)."""


UNSET = _Unset()


@dataclass(slots=True, frozen=True)
class TaskRearm:
    """The scheduler's re-arm fields that ride along with a status write.

    scheduled_at (the task's next occurrence, wherever its domain stores it) defaults to
    UNSET because None is a meaningful value the recovery scan writes: an omitted field is
    left untouched, an explicit None clears it.
    """

    scheduled_at: datetime | _Unset | None = UNSET
    occurrence_count: int | None = None
