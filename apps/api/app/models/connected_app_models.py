"""Connected apps: the grant a user gives an outside AI app to act on their GAIA, and how it ends."""

from collections.abc import Iterable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from mcp.shared.auth import OAuthClientMetadata
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.document_models import Document, UserScopedDocument
from app.models.execute_models import AllowedEffect
from app.models.field_types import NonBlankStr


class ConnectedAppScope(StrEnum):
    """What a connected app may do for a user; gaia:write implies gaia:read."""

    READ = "gaia:read"
    WRITE = "gaia:write"

    @classmethod
    def granted_by(cls, requested: Iterable["ConnectedAppScope"]) -> list["ConnectedAppScope"]:
        """The scopes a grant holds for the ones requested: read always, plus write when asked."""
        asked = set(requested)
        return [scope for scope in cls if scope is cls.READ or scope in asked]


class ConnectedAppAccess(StrEnum):
    """What a request on a grant may do: the product's word for a scope set, also the catalog's."""

    READ = "read"
    READ_WRITE = "read_write"

    @classmethod
    def of(cls, scopes: Iterable[ConnectedAppScope]) -> "ConnectedAppAccess":
        return cls.READ_WRITE if ConnectedAppScope.WRITE in set(scopes) else cls.READ

    @property
    def scopes(self) -> list[ConnectedAppScope]:
        return ConnectedAppScope.granted_by([ConnectedAppScope.WRITE] if self.can_write else [])

    @property
    def can_write(self) -> bool:
        return self is ConnectedAppAccess.READ_WRITE

    @property
    def effect(self) -> AllowedEffect:
        """What dispatch lets a call on this access run."""
        return AllowedEffect.READ_WRITE if self.can_write else AllowedEffect.READ_ONLY

    def capped_by(self, ceiling: "ConnectedAppAccess") -> "ConnectedAppAccess":
        """The narrower of the two, so a grant narrowed in Settings beats an older token's ceiling."""
        return ConnectedAppAccess.of(set(self.scopes) & set(ceiling.scopes))


class ConnectedAppRegistration(StrEnum):
    """How an app introduced itself; derived from its client_id, never stored."""

    DCR = "dcr"
    CIMD = "cimd"

    @classmethod
    def of(cls, client_id: str) -> "ConnectedAppRegistration":
        # A DCR id is a uuid the library minted; a CIMD id is the https URL of the app's document.
        return cls.CIMD if client_id.startswith("https://") else cls.DCR


class ConnectedAppGrantStatus(StrEnum):
    """Lifecycle of a grant or of one device's credential under it; revoking either is final."""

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
    scopes: list[ConnectedAppScope]
    status: ConnectedAppGrantStatus = ConnectedAppGrantStatus.ACTIVE
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_seen_at: datetime
    revoked_at: datetime | None = None
    revoke_reason: ConnectedAppRevokeReason | None = None

    @field_validator("scopes")
    @classmethod
    def _in_scope_order(cls, scopes: list[ConnectedAppScope]) -> list[ConnectedAppScope]:
        return [scope for scope in ConnectedAppScope if scope in scopes]

    @model_validator(mode="after")
    def _revocation_is_whole(self) -> "ConnectedAppGrantDocument":
        revoked = self.status is ConnectedAppGrantStatus.REVOKED
        if revoked != (self.revoked_at is not None) or revoked != (self.revoke_reason is not None):
            raise ValueError("a revoked grant records when and why, and only a revoked grant does")
        return self

    @property
    def is_active(self) -> bool:
        return self.status is ConnectedAppGrantStatus.ACTIVE


class ConnectedAppGrantRevocation(BaseModel):
    """The one write that ends a grant: status, when and why together, as the table's CHECK demands."""

    model_config = ConfigDict(extra="forbid")

    status: Literal[ConnectedAppGrantStatus.REVOKED]
    revoked_at: datetime
    revoke_reason: ConnectedAppRevokeReason


class ConnectedAppGrantScopes(BaseModel):
    """A grant's scopes and last use, written together when a consent widens it or Settings narrows it."""

    model_config = ConfigDict(extra="forbid")

    scopes: list[ConnectedAppScope] | None = None
    last_seen_at: datetime | None = None


class ConnectedAppCredentialDocument(UserScopedDocument):
    """One device's rotating refresh credential under a grant, with that device's scope ceiling.

    Only SHA-256 hashes are stored; previous_refresh_token_hash keeps the just-rotated value so a
    replay of it is detectable.
    """

    grant_id: NonBlankStr
    scopes: list[ConnectedAppScope]
    status: ConnectedAppGrantStatus = ConnectedAppGrantStatus.ACTIVE
    refresh_token_hash: NonBlankStr
    previous_refresh_token_hash: str | None = None
    last_seen_at: datetime
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def is_active(self) -> bool:
        return self.status is ConnectedAppGrantStatus.ACTIVE


class ConnectedAppCredentialUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scopes: list[ConnectedAppScope] | None = None
    status: ConnectedAppGrantStatus | None = None
    refresh_token_hash: str | None = None
    previous_refresh_token_hash: str | None = None
    last_seen_at: datetime | None = None


class ConnectedAppClientDocument(Document):
    """A registered app: a DCR registration, or the cached copy of a CIMD document. Not per user."""

    client_id: NonBlankStr
    client_metadata: OAuthClientMetadata
    client_secret_hash: str | None = None
    client_id_issued_at: datetime
    refreshed_at: datetime

    @property
    def registration(self) -> ConnectedAppRegistration:
        return ConnectedAppRegistration.of(self.client_id)


class ConnectedAppClientUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_metadata: OAuthClientMetadata | None = None
    client_secret_hash: str | None = None
    refreshed_at: datetime | None = None
