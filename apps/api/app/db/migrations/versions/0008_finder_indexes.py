"""Indexes for the finders whose filter no index served.

The contract suite's EXPLAIN check found three sweeps reading whole tables: the trigger-expiry
sweep over todo_trigger_subscriptions.expires_at, the cleanup sweep for onboarding stuck at
personalization, and the explore-template listing. Each index is built CONCURRENTLY, so writes
continue while it builds.

Revision ID: 0008_finder_indexes
Revises: 0007_vector_foreign_keys
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0008_finder_indexes"
down_revision: str | Sequence[str] | None = "0007_vector_foreign_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: (index, table, columns, partial predicate)
INDEXES: tuple[tuple[str, str, list[str], str], ...] = (
    (
        "ix_todo_trigger_subscriptions_expires_at",
        "todo_trigger_subscriptions",
        ["expires_at"],
        "expires_at IS NOT NULL",
    ),
    (
        "ix_user_onboarding_personalization_pending_updated_at",
        "user_onboarding",
        ["updated_at"],
        "phase = 'personalization_pending'",
    ),
    ("ix_workflows_explore", "workflows", ["id"], "is_explore"),
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, columns, predicate in INDEXES:
            op.create_index(
                name,
                table,
                columns,
                postgresql_where=sa.text(predicate),
                postgresql_concurrently=True,
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, _, _ in INDEXES:
            op.drop_index(name, table_name=table, postgresql_concurrently=True)
