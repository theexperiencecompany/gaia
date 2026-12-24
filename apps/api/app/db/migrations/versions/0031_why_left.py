"""Add user_why_left: the answer link and answer for the "What stopped you?" email.

Revision ID: 0031_why_left
Revises: 0030_forgotten_exchanges
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0031_why_left"
down_revision: str | Sequence[str] | None = "0030_forgotten_exchanges"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_why_left",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "reason IN ('just_looking', 'payment_failed', 'too_expensive', 'unsure_what_it_does')",
            name=op.f("user_why_left_reason_check"),
        ),
        sa.CheckConstraint("token <> ''", name=op.f("user_why_left_token_nonblank_check")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("user_why_left_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("user_why_left_pkey")),
        sa.UniqueConstraint("token", name=op.f("user_why_left_token_key")),
        comment='A user\'s answer link for "What stopped you?", and the answer once given.',
    )


def downgrade() -> None:
    op.drop_table("user_why_left")
