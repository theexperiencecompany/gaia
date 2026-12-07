"""The temporary change log that lets a cutover roll back to Mongo: dropped with Mongo.

Every table moved from a Mongo collection carries two triggers. One stamps updated_at on
each UPDATE, so export-back finds the rows changed since cutover; the other writes a
tombstone per DELETE, so it can replay deletes. A child table's tombstone names its
parent's id, the Mongo document the deleted row was part of.
"""

from datetime import datetime

from sqlalchemy import DateTime, Index, PrimaryKeyConstraint, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base

TOUCH_UPDATED_AT = "rollback_touch_updated_at"
LOG_DELETE = "rollback_log_delete"

CREATE_FUNCTIONS: tuple[str, ...] = (
    f"""
    CREATE FUNCTION {TOUCH_UPDATED_AT}() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        NEW.updated_at := now();
        RETURN NEW;
    END
    $$
    """,
    """
    CREATE FUNCTION rollback_log_delete() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        INSERT INTO row_tombstones (table_name, id, user_id, deleted_at)
        VALUES (TG_TABLE_NAME, to_jsonb(OLD) ->> TG_ARGV[0], to_jsonb(OLD) ->> 'user_id', now())
        ON CONFLICT DO NOTHING;
        RETURN OLD;
    END
    $$
    """,
)
DROP_FUNCTIONS: tuple[str, ...] = (
    f"DROP FUNCTION {LOG_DELETE}()",
    f"DROP FUNCTION {TOUCH_UPDATED_AT}()",
)


class RowTombstoneRow(Base):
    """A row deleted since cutover: its table, the Mongo document id it belonged to, and when."""

    __tablename__ = "row_tombstones"

    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    id: Mapped[str] = mapped_column(Text, nullable=False)
    #: The deleted row's owner, where it has one: with id, the key of a document keyed per user.
    user_id: Mapped[str | None] = mapped_column(Text)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        PrimaryKeyConstraint("table_name", "id", "deleted_at"),
        Index("ix_row_tombstones_deleted_at", "deleted_at"),
    )


def attach_triggers(table: str, document_id_column: str = "id") -> list[str]:
    """Return the DDL that puts both rollback triggers on table; the column holds the Mongo document id."""
    return [
        f"CREATE TRIGGER {TOUCH_UPDATED_AT} BEFORE UPDATE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION {TOUCH_UPDATED_AT}()",
        f"CREATE TRIGGER {LOG_DELETE} AFTER DELETE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION {LOG_DELETE}('{document_id_column}')",
    ]


def detach_triggers(table: str) -> list[str]:
    """Return the DDL that removes both rollback triggers from table."""
    return [
        f"DROP TRIGGER {LOG_DELETE} ON {table}",
        f"DROP TRIGGER {TOUCH_UPDATED_AT} ON {table}",
    ]
