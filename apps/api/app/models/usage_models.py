from datetime import UTC, datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from app.models.document_models import UserScopedDocument
from app.models.payment_models import PlanType
from app.schemas.common import ResponseModel


class UsagePeriod(str, Enum):
    DAY = "day"
    MONTH = "month"


class UsageInfo(BaseModel):
    """Usage information with limit and reset time."""

    used: int
    limit: int
    reset_time: datetime


class FeatureUsage(BaseModel):
    feature_key: str
    feature_title: str
    period: UsagePeriod
    used: int = 0
    limit: int = 0
    reset_time: datetime
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class UserUsageSnapshot(UserScopedDocument):
    """A user's usage snapshot as stored in the ``usage_snapshots`` table.

    User-scoped; ``id`` is the row's ObjectId-format id. ``created_at`` carries a
    90-day retention (app/db/retention.py). Snapshots are hourly-aggregated: a write merges into
    the current hour's row and the base stamps ``updated_at``.
    """

    plan_type: PlanType
    features: list[FeatureUsage] = Field(default_factory=list)
    snapshot_date: datetime = Field(default_factory=lambda: datetime.now(UTC))
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None


class UsageSnapshotUpdate(BaseModel):
    """Typed fields to set on a usage snapshot (the plan tier)."""

    model_config = ConfigDict(extra="forbid")

    plan_type: PlanType | None = None


class HistoryUsagePeriod(BaseModel):
    """Usage counters for one feature/period window in a stored usage snapshot."""

    used: int
    limit: int
    percentage: float


class HistoryFeatureUsage(ResponseModel):
    """Snapshot usage for one feature across its rate-limited periods."""

    title: str
    periods: dict[str, HistoryUsagePeriod] = Field(default_factory=dict)


class UsageHistoryEntry(ResponseModel):
    """One item in the ``GET /usage/history`` response list."""

    date: datetime
    plan_type: str
    features: dict[str, HistoryFeatureUsage]
