"""Unlink memories that extend one still current, a shape EXTENDS wrote until August 2026.

Both are live facts, so both stay. Only the link goes: a memory has at most one child, so
the next update to such a parent failed on uq_memories_parent, and the whole batch with it.

Revision ID: 0049_one_live_memory_per_chain
Revises: 0048_experience_cap
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0049_one_live_memory_per_chain"
down_revision: str | Sequence[str] | None = "0048_experience_cap"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE memories AS child SET parent_id = NULL, relation_type = NULL "
        "FROM memories AS parent "
        "WHERE child.parent_id = parent.id AND parent.is_latest "
        "AND child.relation_type = 'extends'"
    )


def downgrade() -> None:
    """Nothing to undo: which memories were linked is not kept, and no code reads the old shape."""
