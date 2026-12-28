"""Audiences, broadcasts, and who each broadcast goes to."""

from datetime import datetime

from sqlalchemy import ForeignKey, Index, Integer, PrimaryKeyConstraint, Text, UniqueConstraint
from sqlalchemy.orm import Mapped

from app.constants.broadcasts import DEFAULT_PER_DAY, BroadcastStatus, RecipientStatus
from app.db.postgresql import Base
from app.db.tables.columns import (
    AwareDateTime,
    created_at_column,
    jsonb,
    mapped_column,
    members,
    not_blank,
    object_id,
    one_of,
    updated_at_column,
    user_id_column,
)
from app.db.timeline_rules import NotRecorded


class AudienceRow(Base):
    """A named rule for who gets a broadcast; it holds no people, who are found when it is used."""

    __tablename__ = "audiences"
    timeline = NotRecorded("who a staff broadcast goes to")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    rule: Mapped[dict[str, object]] = mapped_column(
        jsonb(), nullable=False, comment="An AudienceRule: every part that is set must hold"
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (UniqueConstraint("name"), object_id(), not_blank("name"))


class BroadcastRow(Base):
    """One email to an audience, sent a little at a time so other email always has room."""

    __tablename__ = "broadcasts"
    timeline = NotRecorded("a staff broadcast; each person's copy is an email entry")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(
        Text, nullable=False, comment="Names the broadcast in its links and in analytics"
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    html: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    source: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(), comment="What Mailroom's editor needs to open the email again; GAIA never reads it"
    )
    audience_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("audiences.id", ondelete="SET NULL")
    )
    rule: Mapped[dict[str, object] | None] = mapped_column(
        jsonb(), comment="The audience's AudienceRule as it was when sending started"
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=BroadcastStatus.DRAFT.value
    )
    per_day: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=str(DEFAULT_PER_DAY)
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()
    started_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(AwareDateTime())

    __table_args__ = (
        UniqueConstraint("key"),
        object_id(),
        not_blank("key"),
        not_blank("name"),
        one_of("status", members(BroadcastStatus)),
        Index("ix_broadcasts_audience_id", "audience_id"),
        Index("ix_broadcasts_status", "status"),
    )


class BroadcastRecipientRow(Base):
    """One person's copy of a broadcast; the key is why nobody gets two."""

    __tablename__ = "broadcast_recipients"
    timeline = NotRecorded("the email it sends is its own entry")

    broadcast_id: Mapped[str] = mapped_column(
        Text, ForeignKey("broadcasts.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = user_id_column()
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=RecipientStatus.WAITING.value
    )
    settled_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="When the email was owed or skipped; NULL while waiting"
    )

    __table_args__ = (
        PrimaryKeyConstraint("broadcast_id", "user_id"),
        one_of("status", members(RecipientStatus)),
        Index("ix_broadcast_recipients_status", "broadcast_id", "status", "settled_at"),
        Index("ix_broadcast_recipients_user_id", "user_id"),
    )
