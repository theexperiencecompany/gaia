"""The grants users give outside AI apps (Claude, ChatGPT, Cursor) to act on their GAIA over MCP."""

from datetime import datetime

from sqlalchemy import CheckConstraint, Index, Text, column
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base
from app.db.tables.columns import (
    AwareDateTime,
    EnumText,
    created_at_column,
    each_one_of,
    members,
    object_id,
    one_of,
    user_id_column,
)
from app.models.connected_app_models import (
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)

_ACTIVE = column("status") == ConnectedAppGrantStatus.ACTIVE.value


class ConnectedAppGrantRow(Base):
    """One user's grant to one connected app: the truth every request checks for its scopes and revocation.

    Revoking is final; consenting again makes a new grant. last_seen_at moves on every token
    refresh, and a grant unseen for CONNECTED_APP_GRANT_IDLE_EXPIRY has expired.
    """

    __tablename__ = "connected_app_grants"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    client_id: Mapped[str] = mapped_column(Text, nullable=False)
    scopes: Mapped[list[ConnectedAppScope]] = mapped_column(ARRAY(Text), nullable=False)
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
    )
