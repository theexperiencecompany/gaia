"""Join master's query indexes (0008_query_indexes) with the brief stack's signal memory changes.

Both revise 0007_open_item_anchors; this merge holds no schema change of its own.

Revision ID: 0015_merge_query_indexes
Revises: 0008_query_indexes, 0008_signal_memory_changes
Create Date: 2026-12-19
"""

from collections.abc import Sequence

revision: str = "0015_merge_query_indexes"
down_revision: str | Sequence[str] | None = ("0008_query_indexes", "0008_signal_memory_changes")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Join the two heads; nothing changes."""


def downgrade() -> None:
    """Split the two heads again; nothing changes."""
