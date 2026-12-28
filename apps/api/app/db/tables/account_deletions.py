"""Accounts waiting to be erased."""

import datetime as dt

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    func,
)
from sqlalchemy.orm import Mapped

from app.constants.account_deletion import (
    DeletionSurface,
)
from app.db.postgresql import Base
from app.db.tables.column_kinds import Reader, recorded_fact
from app.db.tables.columns import (
    USERS_ID,
    AwareDateTime,
    array_of,
    mapped_column,
    members,
    one_of,
    updated_at_column,
)
from app.db.timeline_rules import Records
from app.db.typed_sql import typed_sql
from app.models.payment_models import PlanType


class AccountDeletionRow(Base):
    """An account its owner asked to delete: locked now, erased once erase_after passes. Restoring deletes the row."""

    __tablename__ = "account_deletions"
    timeline = Records("account_deletion", changes=["erase_after"], id="user_id")

    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    requested_at: Mapped[dt.datetime] = mapped_column(AwareDateTime(), nullable=False)
    erase_after: Mapped[dt.datetime] = mapped_column(AwareDateTime(), nullable=False)
    surface: Mapped[str] = mapped_column(Text, nullable=False)
    plan: Mapped[str] = mapped_column(
        Text, nullable=False, comment="The plan when the account asked, which asking then ends"
    )
    had_subscription: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        comment="Whether the account had a subscription GAIA can cancel when it asked",
    )
    connected_apps: Mapped[list[str]] = mapped_column(
        array_of(Text),
        nullable=False,
        server_default="{}",
        comment="The apps connected when the account asked, which asking then disconnects",
    )
    attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default="0",
        comment="Erase runs started; above 0 the account can no longer be restored",
    )
    run_after: Mapped[dt.datetime] = mapped_column(
        AwareDateTime(),
        nullable=False,
        server_default=typed_sql(func.now()),
        comment="When a run may next claim the account: a claim's lease, or the wait after a failure",
    )
    last_error: Mapped[str | None] = mapped_column(Text, **recorded_fact(Reader.OPERATOR_QUERIES))
    updated_at: Mapped[dt.datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id"),
        one_of("surface", members(DeletionSurface)),
        one_of("plan", members(PlanType)),
        Index("ix_account_deletions_erase_after", "erase_after"),
    )
