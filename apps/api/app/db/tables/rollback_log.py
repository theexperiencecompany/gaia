"""The temporary change log that lets a cutover roll back to Mongo: dropped with Mongo.

Every table moved from a Mongo collection carries a trigger that writes a tombstone per
DELETE, so export-back can replay deletes; it finds changed rows by updated_at, which the
permanent touch_updated_at trigger keeps (app/db/tables/touch.py). A child table's tombstone names its
parent's id, the Mongo document the deleted row was part of.
"""

from datetime import datetime

from sqlalchemy import Index, PrimaryKeyConstraint, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base
from app.db.tables.column_kinds import own_handle
from app.db.tables.columns import AwareDateTime

LOG_DELETE = "rollback_log_delete"

CREATE_FUNCTIONS: tuple[str, ...] = (
    """
    CREATE FUNCTION rollback_log_delete() RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
    BEGIN
        INSERT INTO public.row_tombstones (table_name, id, user_id, deleted_at)
        VALUES (TG_TABLE_NAME, to_jsonb(OLD) ->> TG_ARGV[0], to_jsonb(OLD) ->> 'user_id', now())
        ON CONFLICT DO NOTHING;
        RETURN OLD;
    END
    $$
    """,
    "COMMENT ON FUNCTION rollback_log_delete() IS "
    "'Writes a row_tombstones entry for each deleted row so a cutover can roll back to Mongo'",
)
DROP_FUNCTIONS: tuple[str, ...] = (f"DROP FUNCTION {LOG_DELETE}()",)


class RowTombstoneRow(Base):
    """A row deleted since cutover: its table, the Mongo document id it belonged to, and when."""

    __tablename__ = "row_tombstones"

    table_name: Mapped[str] = mapped_column(Text, nullable=False)
    id: Mapped[str] = mapped_column(Text, nullable=False)
    #: The deleted row's owner, where it has one: with id, the key of a document keyed per user.
    user_id: Mapped[str | None] = mapped_column(Text, **own_handle())
    deleted_at: Mapped[datetime] = mapped_column(
        AwareDateTime(), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        PrimaryKeyConstraint("table_name", "id", "deleted_at"),
        Index("ix_row_tombstones_deleted_at", "deleted_at"),
    )


def attach_trigger(table: str, document_id_column: str = "id") -> str:
    """Return the DDL that puts the delete log on table; the column holds the Mongo document id."""
    return (
        f"CREATE TRIGGER {LOG_DELETE} AFTER DELETE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION {LOG_DELETE}('{document_id_column}')"
    )


def detach_trigger(table: str) -> str:
    """Return the DDL that removes the delete log from table."""
    return f"DROP TRIGGER {LOG_DELETE} ON {table}"
