"""The user's inbox as GAIA sorted it, and which replies they let it send by itself."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    text,
)
from sqlalchemy.orm import Mapped

from app.constants.mail_groups import MailGroup, ReplyKind
from app.db.postgresql import Base
from app.db.tables.column_kinds import IdIssuer, external_id
from app.db.tables.columns import (
    AwareDateTime,
    created_at_column,
    mapped_column,
    members,
    not_blank,
    one_of,
    updated_at_column,
    user_id_column,
)


class SortedMailRow(Base):
    """One mail of the user's inbox and the group it is in; kept two weeks."""

    __tablename__ = "sorted_mail"

    user_id: Mapped[str] = user_id_column()
    message_id: Mapped[str] = mapped_column(Text, nullable=False)
    thread_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.INTEGRATION)
    )
    account_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey("user_integration_accounts.id", ondelete="CASCADE"),
        comment="The mailbox it is in; NULL is the primary one",
    )
    from_name: Mapped[str] = mapped_column(Text, nullable=False)
    from_address: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    received_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    mail_group: Mapped[str] = mapped_column(Text, nullable=False)
    question: Mapped[str | None] = mapped_column(
        Text, comment="What a customer asks, in the same words for everyone who asks it"
    )
    answered_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="When the one answer to everyone who asked it went to them"
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "message_id"),
        one_of("mail_group", members(MailGroup)),
        not_blank("question"),
        Index("ix_sorted_mail_user_id_received_at", "user_id", "received_at"),
        Index(
            "ix_sorted_mail_user_id_question",
            "user_id",
            "question",
            postgresql_where=text("question IS NOT NULL AND answered_at IS NULL"),
        ),
        Index("ix_sorted_mail_created_at", "created_at"),
        Index("ix_sorted_mail_account_id", "account_id"),
    )


class ReplyHabitRow(Base):
    """How a user takes one kind of reply GAIA writes, and whether it sends those by itself."""

    __tablename__ = "reply_habits"

    user_id: Mapped[str] = user_id_column()
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    streak: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0", comment="Yeses in a row with no word changed"
    )
    is_auto: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    auto_sent: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    declined_at: Mapped[datetime | None] = mapped_column(
        AwareDateTime(), comment="They said no to it, so it is not offered again"
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "kind"),
        one_of("kind", members(ReplyKind)),
        CheckConstraint("streak >= 0 AND auto_sent >= 0", name="counted"),
    )
