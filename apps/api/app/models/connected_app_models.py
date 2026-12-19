"""Connected apps: the grant a user gives an outside AI app to act on their GAIA, and how it ends."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.document_models import UserScopedDocument
from app.models.field_types import NonBlankStr


class ConnectedAppGrantStatus(StrEnum):
    """Lifecycle of a grant; revoking is final, a new consent makes a new grant."""

    ACTIVE = "active"
    REVOKED = "revoked"


class ConnectedAppRevokeReason(StrEnum):
    USER = "user"
    REFRESH_REUSE = "refresh_reuse"
    IDLE = "idle"
    MEMBER_REMOVED = "member_removed"
    CLIENT = "client"


class ConnectedAppGrantDocument(UserScopedDocument):
    """One user's grant to one connected app."""

    client_id: NonBlankStr
    status: ConnectedAppGrantStatus = ConnectedAppGrantStatus.ACTIVE
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_seen_at: datetime
    revoked_at: datetime | None = None
    revoke_reason: ConnectedAppRevokeReason | None = None

    @model_validator(mode="after")
    def _revocation_is_whole(self) -> "ConnectedAppGrantDocument":
        revoked = self.status is ConnectedAppGrantStatus.REVOKED
        if revoked != (self.revoked_at is not None) or revoked != (self.revoke_reason is not None):
            raise ValueError("a revoked grant records when and why, and only a revoked grant does")
        return self


class ConnectedAppGrantRevocation(BaseModel):
    """The one write that ends a grant: status, when and why together, as the table's CHECK demands."""

    model_config = ConfigDict(extra="forbid")

    status: Literal[ConnectedAppGrantStatus.REVOKED]
    revoked_at: datetime
    revoke_reason: ConnectedAppRevokeReason
