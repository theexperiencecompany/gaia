"""Add audiences, broadcasts, and who each broadcast goes to.

Revision ID: 0043_broadcasts
Revises: 0042_news_topic
Create Date: 2026-12-25
"""

from collections.abc import Sequence
from datetime import datetime

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.db.tables.touch import drop_touch_trigger, touch_trigger

revision: str = "0043_broadcasts"
down_revision: str | Sequence[str] | None = "0042_news_topic"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("now()")


def _moment(name: str, *, nullable: bool = False, comment: str | None = None) -> sa.Column[datetime]:
    default = None if nullable else _NOW
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=default,
        nullable=nullable,
        comment=comment,
    )


def _json(name: str, comment: str, *, nullable: bool = True) -> sa.Column[object]:
    column = postgresql.JSONB(astext_type=sa.Text())
    return sa.Column(name, column, nullable=nullable, comment=comment)


def upgrade() -> None:
    op.create_table(
        "audiences",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        _json("rule", "An AudienceRule: every part that is set must hold", nullable=False),
        _moment("created_at"),
        _moment("updated_at"),
        sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f("audiences_id_object_id_check")),
        sa.CheckConstraint("name <> ''", name=op.f("audiences_name_nonblank_check")),
        sa.PrimaryKeyConstraint("id", name=op.f("audiences_pkey")),
        sa.UniqueConstraint("name", name=op.f("audiences_name_key")),
        comment="A named rule for who gets a broadcast; it holds no people, who are found when it is used.",
    )
    op.create_table(
        "broadcasts",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column(
            "key",
            sa.Text(),
            nullable=False,
            comment="Names the broadcast in its links and in analytics",
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), server_default="", nullable=False),
        sa.Column("html", sa.Text(), server_default="", nullable=False),
        _json(
            "source", "What Mailroom's editor needs to open the email again; GAIA never reads it"
        ),
        sa.Column("audience_id", sa.Text(), nullable=True),
        _json("rule", "The audience's AudienceRule as it was when sending started"),
        sa.Column("status", sa.Text(), server_default="draft", nullable=False),
        sa.Column("per_day", sa.Integer(), server_default="500", nullable=False),
        _moment("created_at"),
        _moment("updated_at"),
        _moment("started_at", nullable=True),
        _moment("finished_at", nullable=True),
        sa.CheckConstraint("id ~ '^[0-9a-f]{24}$'", name=op.f("broadcasts_id_object_id_check")),
        sa.CheckConstraint("key <> ''", name=op.f("broadcasts_key_nonblank_check")),
        sa.CheckConstraint("name <> ''", name=op.f("broadcasts_name_nonblank_check")),
        sa.CheckConstraint(
            "status IN ('cancelled', 'draft', 'paused', 'sending', 'sent')",
            name=op.f("broadcasts_status_check"),
        ),
        sa.ForeignKeyConstraint(
            ["audience_id"],
            ["audiences.id"],
            name=op.f("broadcasts_audience_id_fkey"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("broadcasts_pkey")),
        sa.UniqueConstraint("key", name=op.f("broadcasts_key_key")),
        comment="One email to an audience, sent a little at a time so other email always has room.",
    )
    op.create_index("ix_broadcasts_audience_id", "broadcasts", ["audience_id"], unique=False)
    op.create_index("ix_broadcasts_status", "broadcasts", ["status"], unique=False)
    op.create_table(
        "broadcast_recipients",
        sa.Column("broadcast_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="waiting", nullable=False),
        _moment(
            "settled_at",
            nullable=True,
            comment="When the email was owed or skipped; NULL while waiting",
        ),
        sa.CheckConstraint(
            "status IN ('owed', 'skipped', 'waiting')",
            name=op.f("broadcast_recipients_status_check"),
        ),
        sa.ForeignKeyConstraint(
            ["broadcast_id"],
            ["broadcasts.id"],
            name=op.f("broadcast_recipients_broadcast_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("broadcast_recipients_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "broadcast_id", "user_id", name=op.f("broadcast_recipients_pkey")
        ),
        comment="One person's copy of a broadcast; the key is why nobody gets two.",
    )
    op.create_index(
        "ix_broadcast_recipients_status",
        "broadcast_recipients",
        ["broadcast_id", "status", "settled_at"],
        unique=False,
    )
    op.create_index(
        "ix_broadcast_recipients_user_id", "broadcast_recipients", ["user_id"], unique=False
    )
    op.create_index(
        "ix_outbox_effect_updated_at", "outbox", ["effect", "updated_at"], unique=False
    )
    for table in ("audiences", "broadcasts"):
        op.execute(touch_trigger(table))


def downgrade() -> None:
    for table in ("audiences", "broadcasts"):
        op.execute(drop_touch_trigger(table))
    op.drop_index("ix_outbox_effect_updated_at", table_name="outbox")
    op.drop_table("broadcast_recipients")
    op.drop_table("broadcasts")
    op.drop_table("audiences")
