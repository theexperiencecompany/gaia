"""Let a person turn off one sort of GAIA's email and keep the rest.

Revision ID: 0038_email_topics
Revises: 0037_daily_product_totals
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0038_email_topics"
down_revision: str | Sequence[str] | None = "0037_daily_product_totals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "email_topic_prefs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="EmailTopic name to on/off; a topic not listed is on",
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "email_topic_prefs")
