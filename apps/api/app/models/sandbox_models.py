"""Models for per-user E2B sandbox lifecycle (the ``e2b_sandboxes`` collection)."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from app.models.document_models import StoredDocument
from app.models.field_types import Int32, NonBlankStr


class E2bSandboxState(str, Enum):
    """Lifecycle states the repository writes to ``e2b_sandboxes.state``.

    ``str``-valued so the repository's raw ``$set`` writes (plain strings) and
    its ``{"state": {"$ne": "dead"}}`` filters keep working untouched.
    """

    ACTIVE = "active"
    PAUSED = "paused"
    DEAD = "dead"


class E2bSandboxDocument(StoredDocument):
    """A user's E2B sandbox record — one per user, keyed by ``user_id``.

    ``last_canary_ts`` is an ISO-format string; the other timestamps are datetimes.
    There is no ``updated_at`` field, so the repository's raw writes carry their
    own values with no base auto-stamp.
    """

    user_id: str
    shard_id: Int32
    state: E2bSandboxState
    sandbox_id: NonBlankStr | None = None
    template_id: str | None = None
    workspace_version: Int32 = 0
    total_invocations: Int32 = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_used_at: datetime | None = None
    paused_at: datetime | None = None
    last_canary_ts: str | None = None


@dataclass(frozen=True, slots=True)
class SandboxAcquisition:
    """What one acquire learned about the user's live sandbox, written in one upsert."""

    user_id: str
    sandbox_id: NonBlankStr | None
    template_id: str | None
    shard_id: int
    workspace_version: int
    last_canary_ts: str
    timestamp: datetime


class E2bSandboxUpdate(BaseModel):
    """Sandbox writes are raw ($set/$setOnInsert/$inc), never typed updates."""

    model_config = ConfigDict(extra="forbid")
