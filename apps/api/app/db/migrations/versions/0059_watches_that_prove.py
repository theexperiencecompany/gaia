"""Let a watch keep where it reads, what it has seen, and by when it has to be proven again.

A watch no longer saves an address into a page, waits for a second reading, or keeps its list's
entries in rows of their own. No watch was ever released, so those on a development database end
here: what they saved to read by means nothing to the code that reads now.

Revision ID: 0059_watches_that_prove
Revises: 0058_task_asks
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0059_watches_that_prove"
down_revision: str | Sequence[str] | None = "0058_task_asks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROVEN_AT = "When it was last proven to be looking at the right thing"


def upgrade() -> None:
    _end_watches()
    op.execute("UPDATE task_watches SET source = source - 'pick', condition = condition - 'about'")
    for column in ("confirm_twice", "unconfirmed_value", "unconfirmed_since"):
        _breaking("ban-drop-column", f"ALTER TABLE task_watches DROP COLUMN {column}")
    op.alter_column("task_watches", "last_checked_at", comment=_PROVEN_AT, existing_comment=None)
    op.add_column(
        "task_watches",
        sa.Column(
            "prove_by",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="By when it has to be proven again, or the user hears that GAIA can't see it",
        ),
    )
    op.add_column("task_watches", sa.Column("blind_why", sa.Text(), nullable=True))
    op.add_column(
        "task_watches", sa.Column("blind_told_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "task_watches",
        sa.Column(
            "offer",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="Another place that shows the same, for the user to choose while its page is out of sight",
        ),
    )
    op.add_column(
        "task_watches",
        sa.Column(
            "memory",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'"),
            nullable=False,
            comment="Where on its source it reads, and what it was last asked about",
        ),
    )
    op.add_column(
        "task_watches",
        sa.Column(
            "seen",
            sa.LargeBinary(),
            server_default=sa.text("''"),
            nullable=False,
            comment="A short mark and a day for everything seen on the source, so nothing old is new",
        ),
    )
    op.create_check_constraint(
        op.f("task_watches_only_the_blind_are_told_check"),
        "task_watches",
        "blind_told_at IS NULL OR blind_reason IS NOT NULL",
    )
    op.create_index(
        "ix_task_watches_prove_by",
        "task_watches",
        ["prove_by"],
        postgresql_where=sa.text("blind_told_at IS NULL"),
    )
    _breaking("ban-drop-table", "DROP TABLE task_watch_items")


def downgrade() -> None:
    op.create_table(
        "task_watch_items",
        sa.Column("trigger_id", sa.Text(), nullable=False),
        sa.Column("item_key", sa.Text(), nullable=False),
        sa.Column(
            "seen_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "item_key <> ''", name=op.f("task_watch_items_item_key_nonblank_check")
        ),
        sa.ForeignKeyConstraint(
            ["trigger_id"],
            ["task_watches.trigger_id"],
            name=op.f("task_watch_items_trigger_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("trigger_id", "item_key", name=op.f("task_watch_items_pkey")),
        comment="Something a watch has already told the user about, so it never tells them twice.",
    )
    op.create_index("ix_task_watch_items_seen_at", "task_watch_items", ["seen_at"])
    _end_watches()
    op.execute(
        "UPDATE task_watches SET source = source - ARRAY['pick', 'query', 'tool', 'arguments',"
        " 'is_found'], condition = condition - 'counts'"
    )
    op.execute(
        "-- squawk-ignore require-concurrent-index-deletion\nDROP INDEX ix_task_watches_prove_by"
    )
    _breaking(
        "ban-drop-constraint",
        "ALTER TABLE task_watches DROP CONSTRAINT task_watches_only_the_blind_are_told_check",
    )
    for column in ("prove_by", "blind_why", "blind_told_at", "offer", "memory", "seen"):
        _breaking("ban-drop-column", f"ALTER TABLE task_watches DROP COLUMN {column}")
    op.alter_column("task_watches", "last_checked_at", comment=None, existing_comment=_PROVEN_AT)
    op.add_column(
        "task_watches",
        sa.Column("confirm_twice", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        "task_watches",
        sa.Column(
            "unconfirmed_value",
            sa.Text(),
            nullable=True,
            comment="A change read once, waiting for a second read to agree before anyone is told",
        ),
    )
    op.add_column(
        "task_watches",
        sa.Column("unconfirmed_since", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        op.f("task_watches_unconfirmed_value_has_its_time_check"),
        "task_watches",
        "(unconfirmed_value IS NULL) = (unconfirmed_since IS NULL)",
    )


def _end_watches() -> None:
    """End every watch that reads by what it saved, which the other version can't read."""
    op.execute(
        "UPDATE task_triggers SET status = 'ended', next_fire_at = NULL"
        " WHERE kind = 'watch' AND status <> 'ended'"
    )


def _breaking(rule: str, statement: str) -> None:
    """Run a change squawk flags for old clients: the code that read it ships with this revision."""
    op.execute(f"-- squawk-ignore {rule}\n{statement}")
