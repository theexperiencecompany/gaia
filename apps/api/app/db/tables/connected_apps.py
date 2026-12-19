"""The grants users give outside AI apps (Claude, ChatGPT, Cursor) to act on their GAIA over MCP."""

from datetime import datetime

from sqlalchemy import CheckConstraint, Index, Text, column
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base
from app.db.tables.column_kinds import IdIssuer, external_id
from app.db.tables.columns import (
    AwareDateTime,
    EnumText,
    created_at_column,
    members,
    object_id,
    one_of,
    user_id_column,
)
from app.models.connected_app_models import (
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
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
    )
