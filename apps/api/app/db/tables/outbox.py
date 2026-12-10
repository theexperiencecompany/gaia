"""The outbox: effects a change owes, written in the change's own transaction and run after it commits."""

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    column,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.constants.outbox import OutboxEffect, OutboxStatus
from app.db.postgresql import Base
from app.db.tables.column_kinds import Reader, recorded_fact
from app.db.tables.columns import (
    USERS_ID,
    created_at_column,
    members,
    object_id,
    one_of,
    updated_at_column,
)


class OutboxRow(Base):
    """An effect a committed change owes (an email, a job, a billing follow-up), run until it succeeds or fails for good."""

    __tablename__ = "outbox"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    effect: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="The fact the effect is owed for; one row per (effect, key), so a replay adds none",
    )
    payload: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, comment="The effect's arguments, its payload model dumped as JSON"
    )
    user_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(USERS_ID, ondelete="CASCADE"),
        comment="The user the effect is for; NULL when it is for no account (an anonymous request)",
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=OutboxStatus.PENDING.value
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="When the row may next be claimed: its first run, a retry's backoff, or a claim's lease",
    )
    last_error: Mapped[str | None] = mapped_column(Text, **recorded_fact(Reader.OPERATOR_QUERIES))
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        one_of("effect", members(OutboxEffect)),
        one_of("status", members(OutboxStatus)),
        UniqueConstraint("effect", "key"),
        Index(
            "ix_outbox_run_after_pending",
            "run_after",
            postgresql_where=column("status") == OutboxStatus.PENDING.value,
        ),
        Index(
            "ix_outbox_updated_at_done",
            "updated_at",
            postgresql_where=column("status") == OutboxStatus.DONE.value,
        ),
    )
