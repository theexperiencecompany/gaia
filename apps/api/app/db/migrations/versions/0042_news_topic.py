"""Start news and offers off for whoever had turned tips off before news had a switch.

Revision ID: 0042_news_topic
Revises: 0041_user_mascots
Create Date: 2026-12-25
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0042_news_topic"
down_revision: str | Sequence[str] | None = "0041_user_mascots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE users SET email_topic_prefs = email_topic_prefs || '{\"news\": false}'"
        " WHERE email_topic_prefs @> '{\"tips\": false}' AND NOT email_topic_prefs ? 'news'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE users SET email_topic_prefs = email_topic_prefs - 'news'"
        " WHERE email_topic_prefs ? 'news'"
    )
