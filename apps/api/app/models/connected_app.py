"""SQLAlchemy model for the grant a user gives an outside app, and the scopes it can hold."""

from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from functools import partial
from typing import ClassVar, override

from mcp.shared.auth import OAuthClientMetadata
from sqlalchemy import JSON, DateTime, Dialect, Enum as SQLEnum, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func
from sqlalchemy.types import TypeDecorator

from app.constants.connected_apps import CONNECTED_APP_REFRESH_RETRY_PREFIX
from app.db.sql_base import Base
from app.models.execute_models import AllowedEffect
from app.models.refresh_credential import RefreshCredentialMixin

_ENUM_LENGTH = 32


class ConnectedAppScope(StrEnum):
    """What a connected app may do for a user; gaia:write implies gaia:read."""

    READ = "gaia:read"
    WRITE = "gaia:write"

    @classmethod
    def granted_by(cls, requested: Iterable["ConnectedAppScope"]) -> list["ConnectedAppScope"]:
        """The scopes a grant holds for the ones requested: read always, plus write when asked."""
        asked = set(requested)
        return [scope for scope in cls if scope is cls.READ or scope in asked]


class _ScopeList(TypeDecorator[list[ConnectedAppScope]]):
    impl = JSON
    cache_ok = True

    @override
    def process_bind_param(
        self, value: list[ConnectedAppScope] | None, dialect: Dialect
    ) -> list[str] | None:
        return None if value is None else [scope.value for scope in value]

    @override
    def process_result_value(
        self, value: list[str] | None, dialect: Dialect
    ) -> list[ConnectedAppScope] | None:
        return None if value is None else [ConnectedAppScope(scope) for scope in value]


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


_string_enum = partial(
    SQLEnum,
    native_enum=False,
    length=_ENUM_LENGTH,
    values_callable=lambda members: [member.value for member in members],
)


class ConnectedAppGrant(Base):
    """One user's grant to one connected app; the row is the truth for its scopes and revocation.

    Each device the app runs on holds its own ConnectedAppCredential under the grant; ending
    the grant ends every one of them.
    """

    __tablename__ = "connected_app_grants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(String, nullable=False)
    scopes: Mapped[list[ConnectedAppScope]] = mapped_column(_ScopeList, nullable=False)
    status: Mapped[ConnectedAppGrantStatus] = mapped_column(
        _string_enum(ConnectedAppGrantStatus),
        nullable=False,
        default=ConnectedAppGrantStatus.ACTIVE,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoke_reason: Mapped[ConnectedAppRevokeReason | None] = mapped_column(
        _string_enum(ConnectedAppRevokeReason), nullable=True
    )
    #: Bumped on every refresh of any of its credentials; the 90-day idle expiry reads it.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "uq_connected_app_grants_active",
            "user_id",
            "client_id",
            unique=True,
            postgresql_where=status == ConnectedAppGrantStatus.ACTIVE,
            sqlite_where=status == ConnectedAppGrantStatus.ACTIVE,
        ),
        # The client prune's NOT EXISTS and the Settings list join read active grants by app.
        Index(
            "ix_connected_app_grants_client_active",
            "client_id",
            postgresql_where=status == ConnectedAppGrantStatus.ACTIVE,
            sqlite_where=status == ConnectedAppGrantStatus.ACTIVE,
        ),
    )

    @property
    def is_active(self) -> bool:
        return self.status == ConnectedAppGrantStatus.ACTIVE


class ConnectedAppCredential(RefreshCredentialMixin, Base):
    """One device's rotating refresh credential under a grant, with that device's scope ceiling."""

    __tablename__ = "connected_app_credentials"
    refresh_retry_prefix: ClassVar[str] = CONNECTED_APP_REFRESH_RETRY_PREFIX

    grant_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("connected_app_grants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    scopes: Mapped[list[ConnectedAppScope]] = mapped_column(_ScopeList, nullable=False)
    status: Mapped[ConnectedAppGrantStatus] = mapped_column(
        _string_enum(ConnectedAppGrantStatus),
        nullable=False,
        default=ConnectedAppGrantStatus.ACTIVE,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), nullable=False
    )

    @property
    def is_active(self) -> bool:
        return self.status == ConnectedAppGrantStatus.ACTIVE


class _ClientMetadataColumn(TypeDecorator[OAuthClientMetadata]):
    """RFC 7591 metadata as validated JSON; the secret is a column of its own, never in here."""

    impl = JSON
    cache_ok = True

    @override
    def process_bind_param(
        self, value: OAuthClientMetadata | None, dialect: Dialect
    ) -> dict[str, object] | None:
        return None if value is None else value.model_dump(mode="json", exclude_none=True)

    @override
    def process_result_value(
        self, value: dict[str, object] | None, dialect: Dialect
    ) -> OAuthClientMetadata | None:
        return None if value is None else OAuthClientMetadata.model_validate(value)


class ConnectedAppClient(Base):
    """A registered app: a DCR registration, or the cached copy of a CIMD document. Not per user."""

    __tablename__ = "connected_app_clients"

    client_id: Mapped[str] = mapped_column(String, primary_key=True)
    client_metadata: Mapped[OAuthClientMetadata] = mapped_column(
        _ClientMetadataColumn, nullable=False
    )
    # DCR confidential clients only: SHA-256 of the secret /register returned once, never the secret.
    client_secret_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    client_id_issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # CIMD: when the document was last fetched. DCR: the registration time.
    refreshed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_connected_app_clients_refreshed_at", "refreshed_at"),)

    @property
    def registration(self) -> ConnectedAppRegistration:
        return ConnectedAppRegistration.of(self.client_id)
