"""Users own the rows of the tables that predate Alembic.

Users live in Postgres from the identity port on, so the tables created before Alembic owned
the schema (memory, every vector store, OAuth and MCP credentials, bridge devices) get their user_id foreign key to
users ON DELETE CASCADE. Each is added NOT VALID: rows written while users lived in Mongo are
checked once the transfer has loaded every user (VALIDATE CONSTRAINT then), and every new
write is checked now.

Revision ID: 0003_identity_foreign_keys
Revises: 0002_mongo_tables
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_identity_foreign_keys"
down_revision: str | Sequence[str] | None = "0002_mongo_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The tables created before Alembic whose user_id now references users.
USER_OWNED_TABLES = (
    "memories",
    "memory_embeddings",
    "memory_episode_embeddings",
    "memory_conversation_chunks",
    "todo_embeddings",
    "canvas_embeddings",
    "document_embeddings",
    "memory_entities",
    "memory_graph_edges",
    "memory_episodes",
    "memory_documents",
    "bridge_devices",
    "bridge_device_mcp_servers",
    "oauth_tokens",
    "mcp_credentials",
)


def upgrade() -> None:
    for table in USER_OWNED_TABLES:
        op.create_foreign_key(
            f"{table}_user_id_fkey",
            table,
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
            postgresql_not_valid=True,
        )


def downgrade() -> None:
    for table in USER_OWNED_TABLES:
        op.drop_constraint(f"{table}_user_id_fkey", table, type_="foreignkey")
