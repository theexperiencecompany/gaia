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

from app.db.tables.touch import CREATE_TOUCH_FUNCTIONS, DROP_TOUCH_FUNCTION, touch_trigger

revision: str = "0001_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Each closed value set as (table, column, members, the native enum type older builds stored
#: it in, if any). Text plus a CHECK, so growing a set never alters a type.
_CLOSED_SETS: tuple[tuple[str, str, tuple[str, ...], str | None], ...] = (
    ("bridge_devices", "status", ("active", "revoked"), "devicestatus"),
    ("bridge_device_mcp_servers", "status", ("connected", "error"), "deviceserverstatus"),
    ("mcp_credentials", "auth_type", ("none", "oauth", "bearer"), "mcpauthtype"),
    ("mcp_credentials", "status", ("pending", "connected", "error"), "mcpcredentialstatus"),
    ("memories", "kind", ("fact", "experience"), None),
    ("memories", "shelf_life", ("durable", "state", "task", "journal"), None),
    ("memories", "relation_type", ("updates", "extends", "derives"), None),
    (
        "memories",
        "source_type",
        ("conversation", "tool", "email", "manual", "migration"),
        None,
    ),
    (
        "memory_entities",
        "entity_type",
        ("person", "place", "organization", "project", "topic", "other"),
        None,
    ),
    ("memory_documents", "doc_type", ("user_md", "memory_md", "agenda_md", "people_md"), None),
)
#: The tables here with created_at, which an INSERT that brings none stamps with now().
_CREATED_TABLES: tuple[str, ...] = (
    "bridge_devices",
    "bridge_device_mcp_servers",
    "mcp_credentials",
    "memories",
    "memory_embeddings",
    "memory_entities",
    "memory_episodes",
    "memory_episode_embeddings",
    "memory_conversation_chunks",
    "memory_graph_edges",
    "catalog_embeddings",
)
#: The tables here with updated_at, which the touch_updated_at trigger owns.
_TOUCHED_TABLES: tuple[str, ...] = (
    "bridge_devices",
    "bridge_device_mcp_servers",
    "mcp_credentials",
    "memories",
    "memory_documents",
    "memory_embeddings",
    "memory_episodes",
    "catalog_embeddings",
    "todo_embeddings",
    "canvas_embeddings",
    "document_embeddings",
    "public_integration_embeddings",
)

# Columns later builds added to tables that already existed; NOT NULL ones carry the
# default the old bootstrap gave existing rows.
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("memories", "shelf_life", "text NOT NULL DEFAULT 'durable'"),
    ("bridge_device_mcp_servers", "kind", "text NOT NULL DEFAULT 'stdio'"),
    ("bridge_devices", "client", "text"),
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
    ("mcp_credentials", "token_expires_at"),
    ("mcp_credentials", "connected_at"),
    ("mcp_credentials", "created_at"),
    ("mcp_credentials", "updated_at"),
)
#: Columns older builds stored as ISO text; each holds an instant with its offset.
_TEXT_TIMESTAMPTZ_COLUMNS: tuple[tuple[str, str], ...] = (("canvas_embeddings", "revision"),)


_MEMORIES_SEARCH_TSV = (
    "setweight(to_tsvector('english', content), 'A') || "
    "setweight(to_tsvector('english', replace(category_path, '/', ' ')), 'B')"
)


def _create_tables() -> None:
    op.create_table(
        "bridge_devices",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=True),
        sa.Column("daemon_version", sa.Text(), nullable=True),
        sa.Column("client", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("refresh_token_hash", sa.Text(), nullable=False),
        sa.Column("previous_refresh_token_hash", sa.Text(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="bridge_devices_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "mcp_credentials",
        sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("integration_id", sa.Text(), nullable=False),
        sa.Column("auth_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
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
        sa.Column("id", sa.UUID(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("shelf_life", sa.Text(), server_default="durable", nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("category_path", sa.Text(), nullable=False),
        sa.Column("occurred_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("occurred_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mentioned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_latest", sa.Boolean(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("root_id", sa.UUID(), nullable=True),
        sa.Column("relation_type", sa.Text(), nullable=True),
        sa.Column("is_forgotten", sa.Boolean(), nullable=False),
        sa.Column("forget_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("forget_reason", sa.Text(), nullable=True),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=True),
        sa.Column("importance", sa.Float(), nullable=False),
        sa.Column(
            "search_tsv",
            postgresql.TSVECTOR(),
            sa.Computed(_MEMORIES_SEARCH_TSV, persisted=True),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memories_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_documents",
        sa.Column("id", sa.UUID(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("doc_type", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_documents_pkey"),
        sa.UniqueConstraint("user_id", "doc_type", name="uq_memory_documents_user_doc"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_entities",
        sa.Column("id", sa.UUID(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("name_lower", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_entities_pkey"),
        sa.UniqueConstraint("user_id", "name_lower", name="uq_memory_entities_user_name"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_episodes",
        sa.Column("id", sa.UUID(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_episodes_pkey"),
        sa.UniqueConstraint("user_id", "date", name="uq_memory_episodes_user_date"),
        if_not_exists=True,
    )
    op.create_table(
        "memory_episode_entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("episode_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("time", sa.Text(), server_default="", nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), server_default="", nullable=False),
        sa.PrimaryKeyConstraint("id", name="memory_episode_entries_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "bridge_device_mcp_servers",
        sa.Column("id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("device_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("integration_id", sa.Text(), nullable=False),
        sa.Column("server_key", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), server_default="stdio", nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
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
        sa.Column("id", sa.UUID(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("source_entity_id", sa.UUID(), nullable=False),
        sa.Column("target_entity_id", sa.UUID(), nullable=False),
        sa.Column("relationship", sa.Text(), nullable=False),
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
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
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
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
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
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        _vector("embedding"),
        _stamp("created_at"),
        sa.PrimaryKeyConstraint("id", "model", name="memory_conversation_chunks_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "catalog_embeddings",
        sa.Column("namespace", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        _vector("embedding"),
        _stamp("created_at"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("namespace", "key", "model", name="catalog_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "todo_embeddings",
        sa.Column("todo_id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("completed", sa.Boolean(), nullable=False),
        sa.Column("priority", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Text(), nullable=True),
        _vector("embedding"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("todo_id", "model", name="todo_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "canvas_embeddings",
        sa.Column("todo_id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("completed", sa.Boolean(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revision", sa.DateTime(timezone=True), nullable=True),
        sa.Column("snippet", sa.Text(), nullable=False),
        _vector("embedding"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("todo_id", "model", name="canvas_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "document_embeddings",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("file_id", sa.Text(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        _vector("embedding"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("id", "model", name="document_embeddings_pkey"),
        if_not_exists=True,
    )
    op.create_table(
        "public_integration_embeddings",
        sa.Column("integration_id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        _vector("embedding"),
        _stamp("updated_at"),
        sa.PrimaryKeyConstraint("integration_id", "model", name="public_integration_embeddings_pkey"),
        if_not_exists=True,
    )

_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_bridge_devices_previous_refresh_token_hash", "bridge_devices", ("previous_refresh_token_hash",)),
    ("ix_bridge_devices_refresh_token_hash", "bridge_devices", ("refresh_token_hash",)),
    ("ix_bridge_devices_user_id", "bridge_devices", ("user_id",)),
    ("ix_memories_category_path", "memories", ("category_path",)),
    ("ix_memories_user_category", "memories", ("user_id", "category_path")),
    ("ix_memories_user_created", "memories", ("user_id", "created_at")),
    ("ix_memories_user_latest", "memories", ("user_id", "is_latest")),
    (
        "ix_bridge_device_mcp_servers_integration_id",
        "bridge_device_mcp_servers",
        ("integration_id",),
    ),
    ("ix_bridge_device_mcp_servers_user_id", "bridge_device_mcp_servers", ("user_id",)),
    # Behind the foreign keys: deleting an entity finds its edges without a scan.
    ("ix_memory_graph_edges_source_entity_id", "memory_graph_edges", ("source_entity_id",)),
    ("ix_memory_graph_edges_target_entity_id", "memory_graph_edges", ("target_entity_id",)),
    ("ix_memory_embeddings_user_model", "memory_embeddings", ("user_id", "model")),
    ("ix_memory_episode_embeddings_user_model", "memory_episode_embeddings", ("user_id", "model")),
    ("ix_memory_episode_entries_episode", "memory_episode_entries", ("episode_id", "id")),
    ("ix_memory_episode_entries_user_id", "memory_episode_entries", ("user_id",)),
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
    ("ix_public_integration_embeddings_model", "public_integration_embeddings", ("model",)),
)


def _unfork_memory_chains() -> None:
    """Keep each memory's earliest successor linked; an older build superseded some memories twice.

    A later sibling keeps its root_id, so its chain's history still lists it.
    """
    op.execute(
        "UPDATE memories SET parent_id = NULL FROM ("
        "SELECT id, row_number() OVER (PARTITION BY parent_id ORDER BY created_at, id) AS position "
        "FROM memories WHERE parent_id IS NOT NULL) AS sibling "
        "WHERE memories.id = sibling.id AND sibling.position > 1"
    )


def _create_indexes() -> None:
    # Redundant: ix_memories_user_category, _user_created and _user_latest each lead with user_id.
    op.drop_index("ix_memories_user_id", table_name="memories", if_exists=True)
    for name, table, columns in _INDEXES:
        op.create_index(name, table, list(columns), if_not_exists=True)
    op.create_index(
        "ix_memories_search_tsv",
        "memories",
        ["search_tsv"],
        postgresql_using="gin",
        if_not_exists=True,
    )
    op.create_index(
        "ix_memories_forget_after",
        "memories",
        ["forget_after"],
        postgresql_where=sa.text("is_forgotten IS FALSE AND forget_after IS NOT NULL"),
        if_not_exists=True,
    )
    op.create_index(
        "uq_memories_parent",
        "memories",
        ["parent_id"],
        unique=True,
        postgresql_where=sa.text("parent_id IS NOT NULL"),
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
            postgresql_where=sa.column("model") == model,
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
    for table, column in _TEXT_TIMESTAMPTZ_COLUMNS:
        op.execute(
            "DO $$ BEGIN "
            "IF (SELECT data_type FROM information_schema.columns "
            f"WHERE table_name = '{table}' AND column_name = '{column}') "
            "IN ('text', 'character varying') THEN "
            f"ALTER TABLE {table} ALTER COLUMN {column} TYPE timestamptz USING {column}::timestamptz; "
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
    ("memory_episode_entries", "episode_id", "memory_episodes", "CASCADE"),
    ("memory_graph_edges", "memory_id", "memories", "SET NULL"),
    ("memory_graph_edges", "source_entity_id", "memory_entities", "CASCADE"),
    ("memory_graph_edges", "target_entity_id", "memory_entities", "CASCADE"),
    ("bridge_device_mcp_servers", "device_id", "bridge_devices", "CASCADE"),
)
#: Columns older builds had that this schema does not: the vector tables' copies of the todo
#: they embed (the todo owns them), and memories' metadata, which nothing read.
_DROPPED_COLUMNS: tuple[tuple[str, str], ...] = (
    ("memories", "metadata_json"),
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
    for table, column in _DROPPED_COLUMNS:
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


def _adopt_episode_entries() -> None:
    """Move a day's journal lines out of the entries JSONB into rows, in their stored order."""
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'memory_episodes' AND column_name = 'entries') THEN "
        "INSERT INTO memory_episode_entries (episode_id, user_id, time, text, source) "
        "SELECT e.id, e.user_id, coalesce(line.value ->> 'time', ''), "
        "coalesce(line.value ->> 'text', ''), coalesce(line.value ->> 'source', '') "
        "FROM memory_episodes e "
        "CROSS JOIN LATERAL jsonb_array_elements(e.entries) WITH ORDINALITY AS line(value, position) "
        "ORDER BY e.id, line.position; "
        "ALTER TABLE memory_episodes DROP COLUMN entries; "
        "END IF; END $$"
    )


def _drop_retired_documents() -> None:
    """Delete core documents of a retired type (insights_md, #1094): no successor, and the CHECK refuses them."""
    (live,) = (values for table, column, values, _ in _CLOSED_SETS if column == "doc_type")
    allowed = ", ".join(f"'{value}'" for value in sorted(live))
    op.execute(f"DELETE FROM memory_documents WHERE doc_type NOT IN ({allowed})")


#: Indexes older builds made that a unique key now leads with the same columns as, so they only cost writes.
_REDUNDANT_INDEXES = (
    "ix_mcp_credentials_user_id",
    "ix_memory_documents_user_id",
    "ix_memory_entities_user_id",
    "ix_memory_episodes_user_id",
    "ix_bridge_device_mcp_servers_device_id",
    "ix_memory_graph_edges_user_id",
    "ix_memory_graph_edges_memory_id",
    "ix_document_embeddings_file_id",
)


def _drop_redundant_indexes() -> None:
    for index in _REDUNDANT_INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {index}")


#: Tables whose integer key an older build made a serial, which becomes an identity column.
_IDENTITY_TABLES = ("mcp_credentials", "bridge_device_mcp_servers")


def _adopt_identity_keys() -> None:
    """Make a serial key GENERATED ALWAYS AS IDENTITY, starting past its largest value."""
    for table in _IDENTITY_TABLES:
        op.execute(
            "DO $$ DECLARE next_id bigint; BEGIN "
            "IF (SELECT is_identity FROM information_schema.columns "
            f"WHERE table_name = '{table}' AND column_name = 'id') = 'NO' THEN "
            f"SELECT coalesce(max(id), 0) + 1 INTO next_id FROM {table}; "
            f"ALTER TABLE {table} ALTER COLUMN id DROP DEFAULT; "
            f"DROP SEQUENCE IF EXISTS {table}_id_seq; "
            f"EXECUTE format('ALTER TABLE {table} ALTER COLUMN id "
            "ADD GENERATED ALWAYS AS IDENTITY (START WITH %s)', next_id); "
            "END IF; END $$"
        )


#: Defaults an older build wrote as varchar literals, restated once the columns are text.
_TEXT_DEFAULTS: tuple[tuple[str, str, str], ...] = (
    ("memories", "shelf_life", "durable"),
    ("bridge_device_mcp_servers", "kind", "stdio"),
)


def _adopt_text_columns() -> None:
    """Retype every varchar column an older build left to text; memories.search_tsv is rebuilt around it."""
    # Postgres refuses to retype a column a generated column reads (search_tsv reads category_path).
    op.execute(
        "DO $$ BEGIN IF (SELECT data_type FROM information_schema.columns WHERE table_name = 'memories' "
        "AND column_name = 'category_path') = 'character varying' THEN "
        "ALTER TABLE memories DROP COLUMN search_tsv; END IF; END $$"
    )
    op.execute(
        "DO $$ DECLARE c record; BEGIN FOR c IN SELECT table_name, column_name "
        "FROM information_schema.columns WHERE table_schema = 'public' "
        "AND data_type = 'character varying' AND table_name <> 'alembic_version' LOOP "
        "EXECUTE format('ALTER TABLE %I ALTER COLUMN %I TYPE text', c.table_name, c.column_name); "
        "END LOOP; END $$"
    )
    op.execute(
        "ALTER TABLE memories ADD COLUMN IF NOT EXISTS search_tsv tsvector "
        f"GENERATED ALWAYS AS ({_MEMORIES_SEARCH_TSV}) STORED"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_memories_search_tsv ON memories USING gin (search_tsv)")
    for table, column, value in _TEXT_DEFAULTS:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT '{value}'")


def _adopt_closed_sets() -> None:
    """Store each closed set as text with a CHECK; an older build's native enum type is dropped."""
    for table, column, values, enum_type in _CLOSED_SETS:
        if enum_type:
            op.execute(
                "DO $$ BEGIN IF (SELECT data_type FROM information_schema.columns "
                f"WHERE table_name = '{table}' AND column_name = '{column}') = 'USER-DEFINED' THEN "
                f"ALTER TABLE {table} ALTER COLUMN {column} TYPE text USING {column}::text; "
                "END IF; END $$"
            )
        name = f"{table}_{column}_check"
        allowed = ", ".join(f"'{value}'" for value in sorted(values))
        # Rebuilt, not kept: one an older build wrote over varchar compares through a cast.
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({allowed})) NOT VALID")
        op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")
    for _, _, _, enum_type in _CLOSED_SETS:
        if enum_type:
            op.execute(f"DROP TYPE IF EXISTS {enum_type}")


def _own_updated_at() -> None:
    """Hand updated_at to the touch_updated_at trigger; an INSERT takes the default."""
    for statement in CREATE_TOUCH_FUNCTIONS:
        op.execute(statement)
    for table in _TOUCHED_TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN updated_at SET DEFAULT now()")
        op.execute(touch_trigger(table))


def _default_created_at() -> None:
    for table in _CREATED_TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN created_at SET DEFAULT now()")


#: Each native JSONB column and why it is a document (COMMENT ON is idempotent, so it adopts too).
_DOCUMENT_COMMENTS: tuple[tuple[str, str, str], ...] = (
    ("catalog_embeddings", "value", "The catalog document this row embeds; read and written whole."),
)


def _describe_documents() -> None:
    for table, column, comment in _DOCUMENT_COMMENTS:
        op.execute(f"COMMENT ON COLUMN {table}.{column} IS '{comment}'")


#: Tables keyed by a uuid the database mints: time-ordered, so new keys append to the index.
UUID_KEYED_TABLES = (
    "memories",
    "memory_documents",
    "memory_entities",
    "memory_episodes",
    "memory_graph_edges",
)


def _default_uuid_keys() -> None:
    for table in UUID_KEYED_TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN id SET DEFAULT uuidv7()")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # Superseded by memory_embeddings; a build before pgvector left it behind.
    op.execute("DROP TABLE IF EXISTS memory_vectors")
    _create_tables()
    _unfork_memory_chains()
    _create_indexes()
    _drop_redundant_indexes()
    _adopt_legacy_columns()
    _adopt_text_columns()
    _adopt_identity_keys()
    _adopt_owned_shape()
    _adopt_episode_entries()
    _drop_retired_documents()
    _adopt_closed_sets()
    _own_updated_at()
    _default_created_at()
    _describe_documents()
    _default_uuid_keys()


def downgrade() -> None:
    for table in (
        "public_integration_embeddings",
        "document_embeddings",
        "canvas_embeddings",
        "todo_embeddings",
        "catalog_embeddings",
        "memory_conversation_chunks",
        "memory_episode_embeddings",
        "memory_episode_entries",
        "memory_embeddings",
        "memory_graph_edges",
        "memory_entity_links",
        "bridge_device_mcp_servers",
        "memory_episodes",
        "memory_entities",
        "memory_documents",
        "memories",
        "mcp_credentials",
        "bridge_devices",
    ):
        op.drop_table(table)
    op.execute(DROP_TOUCH_FUNCTION)
