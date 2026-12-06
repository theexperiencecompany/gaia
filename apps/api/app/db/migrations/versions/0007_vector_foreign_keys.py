"""Each todo, canvas and document vector references what it embeds, and goes with it.

The vector stores predate todos and files living in Postgres, so deleting a todo or a file
removed its vectors by hand. With these keys the delete cascades. Each is added NOT VALID:
vectors written while todos and files lived in Mongo are checked once the transfer has
loaded them (VALIDATE CONSTRAINT then), and every new write is checked now.

Revision ID: 0007_vector_foreign_keys
Revises: 0006_deploy_steps
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_vector_foreign_keys"
down_revision: str | Sequence[str] | None = "0006_deploy_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: (table, column, referenced table, referenced column) for each key.
VECTOR_KEYS: tuple[tuple[str, str, str, str], ...] = (
    ("todo_embeddings", "todo_id", "todos", "id"),
    ("canvas_embeddings", "todo_id", "todos", "id"),
    ("document_embeddings", "file_id", "files", "file_id"),
)


def upgrade() -> None:
    for table, column, referenced, referenced_column in VECTOR_KEYS:
        op.create_foreign_key(
            f"{table}_{column}_fkey",
            table,
            referenced,
            [column],
            [referenced_column],
            ondelete="CASCADE",
            postgresql_not_valid=True,
        )


def downgrade() -> None:
    for table, column, _, _ in VECTOR_KEYS:
        op.drop_constraint(f"{table}_{column}_fkey", table, type_="foreignkey")
