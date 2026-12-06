"""Notifications, the request each one was sent from, and its delivery on every channel."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.constants.notifications import ProactiveMessageClass
from app.db.postgresql import Base
from app.db.tables.columns import (
    OnDelete,
    members,
    object_id,
    one_of,
    owned_reference,
    updated_at_column,
    user_id_column,
)
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
)


class NotificationRow(Base):
    """One notification to a user: its request (request_* columns) and where it stands."""

    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    notification_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = user_id_column()
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_source: Mapped[str] = mapped_column(Text, nullable=False)
    request_type: Mapped[str] = mapped_column(Text, nullable=False, server_default="info")
    request_priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="3")
    request_channels: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="[]",
        comment="The ChannelConfig list the producer asked for, read whole when routing",
    )
    request_content: Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable=False,
        comment="NotificationContent (title, body, actions, rich content), rewritten whole when an action runs",
    )
    request_details: Mapped[dict[str, object] | None] = mapped_column(
        JSONB,
        comment="The kind-discriminated NotificationDetails card payload, written once and read whole",
    )
    request_scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_message_class: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="routine"
    )
    # The notification is history: a deleted chat leaves it, naming no conversation.
    request_conversation_id: Mapped[str | None] = mapped_column(Text)
    request_message: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference(
            "request_conversation_id",
            "conversations",
            OnDelete.SET_NULL,
            parent_key="conversation_id",
        ),
        object_id(),
        one_of("status", members(NotificationStatus)),
        one_of("request_source", members(NotificationSourceEnum)),
        one_of("request_type", members(NotificationType)),
        one_of("request_message_class", members(ProactiveMessageClass)),
        CheckConstraint("request_priority BETWEEN 1 AND 5", name="request_priority_range"),
        UniqueConstraint("notification_id"),
        Index("ix_notifications_user_id_created_at", "user_id", "created_at"),
        Index("ix_notifications_user_id_status_created_at", "user_id", "status", "created_at"),
        Index("ix_notifications_created_at", "created_at"),
        Index(
            "ix_notifications_request_conversation_id",
            "request_conversation_id",
            postgresql_where=text("request_conversation_id IS NOT NULL"),
        ),
    )


class NotificationChannelRow(Base):
    """How one notification's send on one channel went; a channel is claimed once."""

    __tablename__ = "notification_channels"

    notification_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey("notifications.notification_id", ondelete="CASCADE"),
        nullable=False,
    )
    channel_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    skipped: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("notification_id", "channel_type"),
        one_of("status", members(NotificationStatus)),
    )
