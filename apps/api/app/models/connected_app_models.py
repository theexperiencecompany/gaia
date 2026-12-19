"""Connected apps: the scopes an outside AI app can hold on a user's GAIA, and the grant that holds them."""

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.models.document_models import UserScopedDocument
from app.models.field_types import NonBlankStr


class ConnectedAppScope(StrEnum):
    """What a connected app may do for a user; gaia:write implies gaia:read."""

    READ = "gaia:read"
    WRITE = "gaia:write"


class ConnectedAppGrantStatus(StrEnum):
    """Lifecycle of a grant; revoking is final, a new consent makes a new grant."""

    ACTIVE = "active"
    REVOKED = "revoked"


class ConnectedAppRevokeReason(StrEnum):
    USER = "user"
    REFRESH_REUSE = "refresh_reuse"
    IDLE = "idle"
    MEMBER_REMOVED = "member_removed"


class ConnectedAppGrantDocument(UserScopedDocument):
    """One user's grant to one connected app."""

    client_id: NonBlankStr
    scopes: list[ConnectedAppScope]
    status: ConnectedAppGrantStatus = ConnectedAppGrantStatus.ACTIVE
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_seen_at: datetime
    revoked_at: datetime | None = None
    revoke_reason: ConnectedAppRevokeReason | None = None


class ConnectedAppGrantRevocation(BaseModel):
    """The one write that ends a grant: status, when and why together, as the table's CHECK demands."""

    model_config = ConfigDict(extra="forbid")

    status: ConnectedAppGrantStatus = ConnectedAppGrantStatus.REVOKED
    revoked_at: datetime
    revoke_reason: ConnectedAppRevokeReason
