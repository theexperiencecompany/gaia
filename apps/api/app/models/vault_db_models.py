"""SQLAlchemy models for envelope encryption and the vault: data keys, items and their grants."""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    ARRAY,
    Boolean,
    DateTime,
    Enum as SQLEnum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.postgresql import Base


class VaultItemKind(StrEnum):
    LOGIN = "login"
    API_KEY = "api_key"
    NOTE = "note"


class UserDataKey(Base):
    """One user's data key, only ever stored wrapped by the KEK."""

    __tablename__ = "user_data_keys"

    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    wrapped: Mapped[str] = mapped_column(Text, nullable=False)
    kek: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), nullable=False
    )
    wrapped_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), nullable=False
    )


class VaultItem(Base):
    """A secret the user saved: every value column is sealed to its user, item and field."""

    __tablename__ = "vault_items"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[VaultItemKind] = mapped_column(
        SQLEnum(VaultItemKind, values_callable=lambda x: [e.value for e in x]), nullable=False
    )
    hosts: Mapped[list[str]] = mapped_column(ARRAY(String(253)), nullable=False, default=list)
    #: The user's opt-in to typing it on its hosts' subdomains too; off, it is typed on the host alone.
    include_subdomains: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    username: Mapped[str | None] = mapped_column(Text, nullable=True)
    secret: Mapped[str] = mapped_column(Text, nullable=False)
    totp_seed: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), onupdate=func.now(), nullable=False
    )
    secret_updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), nullable=False
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_vault_items_user_name"),)


class VaultGrant(Base):
    """The user's consent for one item: a standing one for a host it is typed on, or a one-shot one.

    A one-shot grant (a sandbox command, a note) names its approval, expires, and is spent by that call.
    """

    __tablename__ = "vault_grants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    item_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("vault_items.id", ondelete="CASCADE"), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(253), nullable=False)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (UniqueConstraint("item_id", "scope", name="uq_vault_grants_item_scope"),)
