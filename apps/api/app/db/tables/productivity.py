"""Tasks with their subtasks and trigger watches, projects, notes, reminders and calendar picks."""

from datetime import datetime

from sqlalchemy import (
    Index,
    PrimaryKeyConstraint,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base
from app.db.tables.columns import (
    created_at_column,
    object_id,
    updated_at_column,
    user_id_column,
)


class NoteRow(Base):
    """A user's note, as rich content plus its plaintext for search."""

    __tablename__ = "notes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = user_id_column()
    content: Mapped[str] = mapped_column(Text, nullable=False)
    plaintext: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        object_id(),
        Index("ix_notes_user_id_created_at", "user_id", text("created_at DESC")),
    )


class CalendarPreferencesRow(Base):
    """The calendars a user chose to surface in the app: one row per user."""

    __tablename__ = "calendar"

    user_id: Mapped[str] = user_id_column()
    selected_calendars: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (PrimaryKeyConstraint("user_id"),)
