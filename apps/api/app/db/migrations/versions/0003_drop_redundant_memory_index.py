"""Drop ix_memories_user_id: every memories query by user is served by an index leading with user_id.

PlanetScale's schema recommendations flagged it; ix_memories_user_category, _user_created and
_user_latest each lead with user_id, so the single-column index only costs writes.

Revision ID: 0003_drop_redundant_memory_index
Revises: 0002_schema
Create Date: 2026-12-07
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_drop_redundant_memory_index"
down_revision: str | Sequence[str] | None = "0002_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("ix_memories_user_id", table_name="memories")


def downgrade() -> None:
    op.create_index("ix_memories_user_id", "memories", ["user_id"])
