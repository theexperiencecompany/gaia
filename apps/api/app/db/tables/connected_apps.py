"""Outside AI apps (Claude, ChatGPT, Cursor) acting on a user's GAIA over MCP: grants, device credentials, apps."""

from datetime import datetime

from sqlalchemy import CheckConstraint, Index, Text, column
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base
from app.db.tables.column_kinds import IdIssuer, external_id
from app.db.tables.columns import (
    AwareDateTime,
    EnumText,
    OnDelete,
    created_at_column,
    each_one_of,
    members,
    object_id,
    one_of,
    owned_reference,
    owner_key,
    user_id_column,
)
from app.models.connected_app_models import (
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)

_ACTIVE = column("status") == ConnectedAppGrantStatus.ACTIVE.value


class ConnectedAppGrantRow(Base):
    """One user's grant to one connected app: the truth every request checks for its revocation.

    Revoking is final; consenting again makes a new grant. last_seen_at moves on every token
    refresh, and a grant unseen for CONNECTED_APP_GRANT_IDLE_EXPIRY has expired.
    """

    __tablename__ = "connected_app_grants"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    client_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.OAUTH_CLIENT)
    )
    scopes: Mapped[list[ConnectedAppScope]] = mapped_column(
        ARRAY(EnumText(ConnectedAppScope)), nullable=False
    )
    status: Mapped[ConnectedAppGrantStatus] = mapped_column(
        EnumText(ConnectedAppGrantStatus), nullable=False
    )
    created_at: Mapped[datetime] = created_at_column()
    last_seen_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    revoke_reason: Mapped[ConnectedAppRevokeReason | None] = mapped_column(
        EnumText(ConnectedAppRevokeReason)
    )

    __table_args__ = (
        object_id(),
        one_of("status", members(ConnectedAppGrantStatus)),
        one_of("revoke_reason", members(ConnectedAppRevokeReason)),
        each_one_of("scopes", members(ConnectedAppScope)),
        CheckConstraint(
            f"(status = '{ConnectedAppGrantStatus.REVOKED.value}') = (revoked_at IS NOT NULL)"
            " AND (revoked_at IS NULL) = (revoke_reason IS NULL)",
            name="revocation_recorded",
        ),
        Index(
            "uq_connected_app_grants_active",
            "user_id",
            "client_id",
            unique=True,
            postgresql_where=_ACTIVE,
        ),
        # The client prune's NOT EXISTS and the Settings list join read active grants by app.
        Index("ix_connected_app_grants_client_id_active", "client_id", postgresql_where=_ACTIVE),
        owner_key(),
    )


class ConnectedAppCredentialRow(Base):
    """One device's rotating refresh credential under a grant, with that device's scope ceiling.

    Only SHA-256 hashes are stored; previous_refresh_token_hash keeps the just-rotated value so a
    replay of it is detectable. Ending the grant ends every credential under it.
    """

    __tablename__ = "connected_app_credentials"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    grant_id: Mapped[str] = mapped_column(Text, nullable=False)
    scopes: Mapped[list[ConnectedAppScope]] = mapped_column(
        ARRAY(EnumText(ConnectedAppScope)), nullable=False
    )
    status: Mapped[ConnectedAppGrantStatus] = mapped_column(
        EnumText(ConnectedAppGrantStatus), nullable=False
    )
    refresh_token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    previous_refresh_token_hash: Mapped[str | None] = mapped_column(Text, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        object_id(),
        owned_reference("grant_id", "connected_app_grants", OnDelete.CASCADE),
        one_of("status", members(ConnectedAppGrantStatus)),
        each_one_of("scopes", members(ConnectedAppScope)),
    )


class ConnectedAppClientRow(Base):
    """A registered app: a DCR registration, or the cached copy of a CIMD document. Not per user."""

    __tablename__ = "connected_app_clients"

    client_id: Mapped[str] = mapped_column(Text, primary_key=True)
    client_metadata: Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable=False,
        comment="RFC 7591 client metadata, validated as OAuthClientMetadata on every read; never the secret",
    )
    client_secret_hash: Mapped[str | None] = mapped_column(
        Text, comment="SHA-256 of a DCR confidential client's secret; NULL for a public client"
    )
    client_id_issued_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    refreshed_at: Mapped[datetime] = mapped_column(
        AwareDateTime(),
        nullable=False,
        index=True,
        comment="CIMD: when the document was last fetched. DCR: the registration time",
    )
