"""SQLAlchemy model for the grant a user gives an outside app, and the scopes it can hold."""

from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from functools import partial
from typing import ClassVar, override

from sqlalchemy import JSON, DateTime, Dialect, Enum as SQLEnum, Index, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func
from sqlalchemy.types import TypeDecorator

from app.constants.connected_apps import CONNECTED_APP_REFRESH_RETRY_PREFIX
from app.db.postgresql import Base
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


class ConnectedAppGrantStatus(StrEnum):
    """Lifecycle of a grant; revoking is final, a new consent makes a new grant."""

    ACTIVE = "active"
    REVOKED = "revoked"


class ConnectedAppRevokeReason(StrEnum):
    USER = "user"
    REFRESH_REUSE = "refresh_reuse"
    IDLE = "idle"
    MEMBER_REMOVED = "member_removed"


_string_enum = partial(
    SQLEnum,
    native_enum=False,
    length=_ENUM_LENGTH,
    values_callable=lambda members: [member.value for member in members],
)


class ConnectedAppGrant(RefreshCredentialMixin, Base):
    """One user's grant to one connected app; the row is the truth for its scopes and revocation."""

    __tablename__ = "connected_app_grants"
    refresh_retry_prefix: ClassVar[str] = CONNECTED_APP_REFRESH_RETRY_PREFIX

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

    __table_args__ = (
        Index(
            "uq_connected_app_grants_active",
            "user_id",
            "client_id",
            unique=True,
            postgresql_where=status == ConnectedAppGrantStatus.ACTIVE,
            sqlite_where=status == ConnectedAppGrantStatus.ACTIVE,
        ),
    )

    @property
    def is_active(self) -> bool:
        return self.status == ConnectedAppGrantStatus.ACTIVE
