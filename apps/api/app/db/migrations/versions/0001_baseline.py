"""Adopt the tables create_all built before Alembic owned the schema.

A database the old startup bootstrap built already holds these tables, possibly from an
older build that lacked a later column or stored naive timestamps: every statement here is
idempotent and brings such a database to exactly what a fresh one gets. That bootstrap's
column backfills and timestamptz promotions end here, as one-time steps.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-04
"""

from collections.abc import Sequence
from datetime import datetime

from alembic import op
import pgvector.sqlalchemy.vector
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ENUMS: dict[str, tuple[str, ...]] = {
    "devicestatus": ("active", "revoked"),
    "deviceserverstatus": ("connected", "error"),
    "mcpauthtype": ("none", "oauth", "bearer"),
    "mcpcredentialstatus": ("pending", "connected", "error"),
}

# Columns later builds added to tables that already existed; NOT NULL ones carry the
# default the old bootstrap gave existing rows.
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("memories", "shelf_life", "varchar(20) NOT NULL DEFAULT 'durable'"),
    ("bridge_device_mcp_servers", "kind", "varchar(20) NOT NULL DEFAULT 'stdio'"),
    ("bridge_devices", "client", "varchar(20)"),
)

#: Each memory embedding model's approximate index, as (index, model, dimensions).
_MEMORY_HNSW_INDEXES: tuple[tuple[str, str, int], ...] = (
    (
        "ix_memory_embeddings_hnsw_mixedbread_ai_mxbai_embed_large_v1",
        "mixedbread-ai/mxbai-embed-large-v1",
        1024,
    ),
    ("ix_memory_embeddings_hnsw_text_embedding_3_small", "text-embedding-3-small", 1536),
)

# Columns early builds created as naive timestamps holding UTC wall-clock time.
_TIMESTAMPTZ_COLUMNS: tuple[tuple[str, str], ...] = (
    ("oauth_tokens", "expires_at"),
    ("oauth_tokens", "created_at"),
    ("oauth_tokens", "updated_at"),
    ("mcp_credentials", "token_expires_at"),
    ("mcp_credentials", "connected_at"),
    ("mcp_credentials", "created_at"),
    ("mcp_credentials", "updated_at"),
)


def _enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*_ENUMS[name], name=name, create_type=False)


def _create_enum_types() -> None:
    for name, values in _ENUMS.items():
        labels = ", ".join(f"'{value}'" for value in values)
        op.execute(
            f"DO $$ BEGIN CREATE TYPE {name} AS ENUM ({labels}); "
            "EXCEPTION WHEN duplicate_object THEN NULL; END $$"
        )


def _create_tables() -> None:
    op.create_table(
        "bridge_devices",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("platform", sa.String(length=60), nullable=True),
        sa.Column("daemon_version", sa.String(length=40), nullable=True),
        sa.Column("client", sa.String(length=20), nullable=True),
        sa.Column("status", _enum("devicestatus"), nullable=False),
        sa.Column("refresh_token_hash", sa.String(length=64), nullable=False),
        sa.Column("previous_refresh_token_hash", sa.String(length=64), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="bridge_devices_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "mcp_credentials",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("integration_id", sa.String(length=100), nullable=False),
        sa.Column("auth_type", _enum("mcpauthtype"), nullable=False),
        sa.Column("status", _enum("mcpcredentialstatus"), nullable=False),
        sa.Column("access_token", sa.Text(), nullable=True),
        sa.Column("refresh_token", sa.Text(), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("client_registration", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="mcp_credentials_pkey"),
        sa.UniqueConstraint("user_id", "integration_id", name="uq_mcp_creds_user_integration"),
        if_not_exists=True,
    )
    op.create_table(
        "memories",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("shelf_life", sa.String(length=20), server_default="durable", nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("category_path", sa.String(length=255), nullable=False),
        sa.Column("occurred_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("occurred_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mentioned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("root_id", sa.UUID(), nullable=True),
        sa.Column("relation_type", sa.String(length=20), nullable=True),
        sa.Column("is_forgotten", sa.Boolean(), nullable=False),
        sa.Column("forget_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("forget_reason", sa.String(length=200), nullable=True),
        sa.Column("source_type", sa.String(length=20), nullable=False),
        sa.Column("source_id", sa.String(), nullable=True),
        sa.Column("importance", sa.Float(), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "search_tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english', content), 'A') || "
                "setweight(to_tsvector('english', replace(category_path, '/', ' ')), 'B')",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memories_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_documents",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("doc_type", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("history", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_documents_pkey"),
        sa.UniqueConstraint("user_id", "doc_type", name="uq_memory_documents_user_doc"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_entities",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("name_lower", sa.String(length=255), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_entities_pkey"),
        sa.UniqueConstraint("user_id", "name_lower", name="uq_memory_entities_user_name"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_episodes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("entries", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_episodes_pkey"),
        sa.UniqueConstraint("user_id", "date", name="uq_memory_episodes_user_date"),
        if_not_exists=True,
    )
    op.create_table(
        "oauth_tokens",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("access_token", sa.Text(), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=True),
        sa.Column("token_data", sa.Text(), nullable=False, comment="JSON serialized token data"),
        sa.Column("scopes", sa.Text(), nullable=True, comment="Space-separated OAuth scopes"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="oauth_tokens_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "bridge_device_mcp_servers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("device_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("integration_id", sa.String(length=100), nullable=False),
        sa.Column("server_key", sa.String(length=120), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=20), server_default="stdio", nullable=False),
        sa.Column("status", _enum("deviceserverstatus"), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("tools_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["bridge_devices.id"],
            name="bridge_device_mcp_servers_device_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="bridge_device_mcp_servers_pkey"),
        sa.UniqueConstraint("device_id", "server_key", name="uq_device_server_key"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_entity_links",
        sa.Column("memory_id", sa.UUID(), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity_id"],
            ["memory_entities.id"],
            name="memory_entity_links_entity_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memories.id"],
            name="memory_entity_links_memory_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("memory_id", "entity_id", name="memory_entity_links_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_graph_edges",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("source_entity_id", sa.UUID(), nullable=False),
        sa.Column("target_entity_id", sa.UUID(), nullable=False),
        sa.Column("relationship", sa.String(length=255), nullable=False),
        sa.Column("memory_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memories.id"],
            name="memory_graph_edges_memory_id_fkey",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_entity_id"],
            ["memory_entities.id"],
            name="memory_graph_edges_source_entity_id_fkey",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_entity_id"],
            ["memory_entities.id"],
            name="memory_graph_edges_target_entity_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="memory_graph_edges_pkey"),
        sa.UniqueConstraint(
            "user_id",
            "source_entity_id",
            "relationship",
            "target_entity_id",
            name="uq_memory_graph_edges_triple",
        ),
        if_not_exists=True,
    )
    _create_vector_tables()


def _vector(name: str) -> sa.Column[list[float]]:
    return sa.Column(name, pgvector.sqlalchemy.vector.VECTOR(), nullable=False)


def _stamp(name: str) -> sa.Column[datetime]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False)


def _create_vector_tables() -> None:
    """The pgvector tables; their user, todo and file keys come once those tables exist."""
    op.create_table(
        "memory_embeddings",
        sa.Column("memory_id", sa.UUID(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        _vector("embedding"),
        _stamp("created_at"),
        _stamp("updated_at"),
        sa.ForeignKeyConstraint(
            ["memory_id"], ["memories.id"], name="memory_embeddings_memory_id_fkey", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("memory_id", "model", name="memory_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_episode_embeddings",
        sa.Column("episode_id", sa.UUID(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        _vector("embedding"),
        _stamp("created_at"),
        sa.ForeignKeyConstraint(
            ["episode_id"],
            ["memory_episodes.id"],
            name="memory_episode_embeddings_episode_id_fkey",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("episode_id", "model", name="memory_episode_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_conversation_chunks",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        _vector("embedding"),
        _stamp("created_at"),
        sa.PrimaryKeyConstraint("id", "model", name="memory_conversation_chunks_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "catalog_embeddings",
        sa.Column("namespace", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        _vector("embedding"),
        _stamp("created_at"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("namespace", "key", "model", name="catalog_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "todo_embeddings",
        sa.Column("todo_id", sa.String(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("completed", sa.Boolean(), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False),
        sa.Column("project_id", sa.String(), nullable=True),
        _vector("embedding"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("todo_id", "model", name="todo_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "canvas_embeddings",
        sa.Column("todo_id", sa.String(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("completed", sa.Boolean(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revision", sa.String(), nullable=True),
        sa.Column("snippet", sa.Text(), nullable=False),
        _vector("embedding"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("todo_id", "model", name="canvas_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "document_embeddings",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("file_id", sa.String(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        _vector("embedding"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("id", "model", name="document_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "public_integration_embeddings",
        sa.Column("integration_id", sa.String(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        _vector("embedding"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("integration_id", "model", name="public_integration_embeddings_pkey"),
        if_not_exists=True,
    )

_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_bridge_devices_previous_refresh_token_hash", "bridge_devices", ("previous_refresh_token_hash",)),
    ("ix_bridge_devices_refresh_token_hash", "bridge_devices", ("refresh_token_hash",)),
    ("ix_bridge_devices_user_id", "bridge_devices", ("user_id",)),
    ("ix_mcp_credentials_user_id", "mcp_credentials", ("user_id",)),
    ("ix_memories_category_path", "memories", ("category_path",)),
    ("ix_memories_user_category", "memories", ("user_id", "category_path")),
    ("ix_memories_user_created", "memories", ("user_id", "created_at")),
    ("ix_memories_user_id", "memories", ("user_id",)),
    ("ix_memories_user_latest", "memories", ("user_id", "is_latest")),
    ("ix_memory_documents_user_id", "memory_documents", ("user_id",)),
    ("ix_memory_entities_user_id", "memory_entities", ("user_id",)),
    ("ix_memory_episodes_user_id", "memory_episodes", ("user_id",)),
    ("ix_oauth_tokens_user_id", "oauth_tokens", ("user_id",)),
    ("ix_bridge_device_mcp_servers_device_id", "bridge_device_mcp_servers", ("device_id",)),
    (
        "ix_bridge_device_mcp_servers_integration_id",
        "bridge_device_mcp_servers",
        ("integration_id",),
    ),
    ("ix_bridge_device_mcp_servers_user_id", "bridge_device_mcp_servers", ("user_id",)),
    ("ix_memory_graph_edges_user_id", "memory_graph_edges", ("user_id",)),
    # Behind the foreign keys: deleting a memory or an entity finds its edges without a scan.
    ("ix_memory_graph_edges_source_entity_id", "memory_graph_edges", ("source_entity_id",)),
    ("ix_memory_graph_edges_target_entity_id", "memory_graph_edges", ("target_entity_id",)),
    ("ix_memory_graph_edges_memory_id", "memory_graph_edges", ("memory_id",)),
    ("ix_memory_embeddings_user_model", "memory_embeddings", ("user_id", "model")),
    ("ix_memory_episode_embeddings_user_model", "memory_episode_embeddings", ("user_id", "model")),
    ("ix_memory_conversation_chunks_user_model", "memory_conversation_chunks", ("user_id", "model")),
    (
        "ix_memory_conversation_chunks_user_source",
        "memory_conversation_chunks",
        ("user_id", "source_id"),
    ),
    ("ix_memory_entity_links_entity_id", "memory_entity_links", ("entity_id",)),
    ("ix_catalog_embeddings_model_namespace", "catalog_embeddings", ("model", "namespace")),
    ("ix_todo_embeddings_user_model", "todo_embeddings", ("user_id", "model")),
    ("ix_canvas_embeddings_user_model", "canvas_embeddings", ("user_id", "model")),
    ("ix_document_embeddings_user_model", "document_embeddings", ("user_id", "model")),
    ("ix_document_embeddings_file_id", "document_embeddings", ("file_id",)),
    ("ix_public_integration_embeddings_model", "public_integration_embeddings", ("model",)),
)


def _create_indexes() -> None:
    for name, table, columns in _INDEXES:
        op.create_index(name, table, list(columns), if_not_exists=True)
    op.create_index(
        "ix_memories_search_tsv",
        "memories",
        ["search_tsv"],
        postgresql_using="gin",
        if_not_exists=True,
    )
    for name, model, dimensions in _MEMORY_HNSW_INDEXES:
        op.create_index(
            name,
            "memory_embeddings",
            [
                sa.literal_column(f"CAST(embedding AS VECTOR({dimensions}))").label(
                    f"embedding_{dimensions}"
                )
            ],
            postgresql_using="hnsw",
            postgresql_ops={f"embedding_{dimensions}": "vector_cosine_ops"},
            postgresql_where=sa.text(f"model = '{model}'"),
            if_not_exists=True,
        )


def _adopt_legacy_columns() -> None:
    for table, column, definition in _ADDED_COLUMNS:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}")
    for table, column in _TIMESTAMPTZ_COLUMNS:
        op.execute(
            "DO $$ BEGIN "
            "IF (SELECT data_type FROM information_schema.columns "
            f"WHERE table_name = '{table}' AND column_name = '{column}') "
            "= 'timestamp without time zone' THEN "
            f"ALTER TABLE {table} ALTER COLUMN {column} "
            f"TYPE timestamptz USING {column} AT TIME ZONE 'UTC'; "
            "END IF; END $$"
        )


#: Each adopted parent's (key, user_id) pair that an owned reference points at.
_OWNER_KEYS: tuple[tuple[str, str], ...] = (
    ("memories", "id"),
    ("memory_entities", "id"),
    ("memory_episodes", "id"),
    ("bridge_devices", "id"),
)
#: (table, column, parent, ON DELETE) for each adopted reference that carries its owner, so a
#: row can only name a parent of its own user; SET NULL clears only the reference.
_OWNED_REFERENCES: tuple[tuple[str, str, str, str], ...] = (
    ("memory_embeddings", "memory_id", "memories", "CASCADE"),
    ("memory_episode_embeddings", "episode_id", "memory_episodes", "CASCADE"),
    ("memory_graph_edges", "memory_id", "memories", "SET NULL"),
    ("memory_graph_edges", "source_entity_id", "memory_entities", "CASCADE"),
    ("memory_graph_edges", "target_entity_id", "memory_entities", "CASCADE"),
    ("bridge_device_mcp_servers", "device_id", "bridge_devices", "CASCADE"),
)
#: Columns the vector tables copied from the todo they embed; the todo owns them.
_COPIED_TODO_COLUMNS: tuple[tuple[str, str], ...] = (
    ("todo_embeddings", "completed"),
    ("todo_embeddings", "priority"),
    ("todo_embeddings", "project_id"),
    ("canvas_embeddings", "title"),
    ("canvas_embeddings", "completed"),
    ("canvas_embeddings", "completed_at"),
)


def _once(constraint: str, statement: str) -> str:
    """Wrap an ADD CONSTRAINT so it runs only where the constraint is not there yet."""
    return (
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint "
        f"WHERE conname = '{constraint}') THEN {statement}; END IF; END $$"
    )


def _adopt_owned_shape() -> None:
    """Bring the adopted tables to the shape this schema owns: owner-carrying keys, no copies."""
    for table, column in _COPIED_TODO_COLUMNS:
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}")
    for table, key in _OWNER_KEYS:
        name = f"{table}_{key}_user_id_key"
        op.execute(_once(name, f"ALTER TABLE {table} ADD CONSTRAINT {name} UNIQUE ({key}, user_id)"))
    for table, column, parent, on_delete in _OWNED_REFERENCES:
        name = f"{table}_{column}_user_id_fkey"
        action = f"SET NULL ({column})" if on_delete == "SET NULL" else on_delete
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {table}_{column}_fkey")
        op.execute(
            _once(
                name,
                f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({column}, user_id) "
                f"REFERENCES {parent} (id, user_id) ON DELETE {action}",
            )
        )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # Superseded by memory_embeddings; a build before pgvector left it behind.
    op.execute("DROP TABLE IF EXISTS memory_vectors")
    _create_enum_types()
    _create_tables()
    _create_indexes()
    _adopt_legacy_columns()
    _adopt_owned_shape()


def downgrade() -> None:
    for table in (
        "public_integration_embeddings",
        "document_embeddings",
        "canvas_embeddings",
        "todo_embeddings",
        "catalog_embeddings",
        "memory_conversation_chunks",
        "memory_episode_embeddings",
        "memory_embeddings",
        "memory_graph_edges",
        "memory_entity_links",
        "bridge_device_mcp_servers",
        "oauth_tokens",
        "memory_episodes",
        "memory_entities",
        "memory_documents",
        "memories",
        "mcp_credentials",
        "bridge_devices",
    ):
        op.drop_table(table)
    for name in _ENUMS:
        op.execute(f"DROP TYPE {name}")
